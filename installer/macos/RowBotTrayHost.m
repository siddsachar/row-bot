// Row-Bot's macOS tray host (Row-Bot.app/Contents/MacOS/row-bot).
//
// The bundle's Contents/Resources/{app,python} is the "seed" version. Updates
// stage further versions in ~/Library/Application Support/Row-Bot/versions/<v>
// and name the active one in state.json there. The host:
//   1. reads state.json and applies the seed rule (the bundle wins when it is
//      newer than active, or when there is no valid state) and the loop guard;
//   2. starts <active>/python/bin/python3 <active>/app/launcher.py with
//      --no-tray --native (or the arguments given after "--");
//   3. starts it again only when it exits with 75, or after a failed start of a
//      version that is not verified yet while the next launch can make
//      progress. Two unverified launches in a row roll back to a runnable
//      previous; a slow start is never stopped (the app may be migrating data);
//   4. leaves the menu-bar item to a launcher from 5.6, so fixes to it come with
//      background updates (S13). It draws its own only when the launcher doesn't
//      claim it in time, ends, gives it back, or is older.
// The same rules live in src/row_bot/install_layout.py, Row-Bot.exe and the
// Linux row-bot wrapper (shared cases: contracts/install-layout/launch-cases.json).
// Run from a download or a disk image, it first offers to move itself to
// Applications; already in an Applications folder (even translocated), never.
// A Row-Bot open from there is quit first: it would go on, on the new files.
#import <Cocoa/Cocoa.h>
#import <Foundation/Foundation.h>
#import <Security/Security.h>
#import <dispatch/dispatch.h>
#import <dlfcn.h>
#import <errno.h>
#import <glob.h>
#import <libproc.h>
#import <signal.h>
#import <stdio.h>
#import <string.h>
#import <sys/file.h>
#import <unistd.h>

static NSString * const RowBotBundleIdentifier = @"ai.row-bot.assistant";
static NSString * const RowBotAppName = @"Row-Bot";
static NSString * const RowBotLauncherStateFileName = @"launcher_state.json";
static NSString * const RowBotPingId = @"row-bot";
static NSString * const RowBotSkipMoveDefaultsKey = @"RowBotDoNotOfferMoveToApplications";
static int const RowBotRelaunchExitCode = 75;
static NSInteger const RowBotMaxUnverifiedLaunches = 2;
static NSTimeInterval const RowBotQuickRelaunch = 30.0;
static NSInteger const RowBotMaxQuickRelaunches = 3;
static NSInteger const RowBotMaxErrorRelaunches = 5;
// The menu-bar item (S13): the host names a claim file in this variable for the launcher it starts, and waits.
// Whoever creates the file first, the launcher or the host, draws the item; the other never does.
static NSString * const RowBotMenuClaimEnv = @"ROW_BOT_HOST_MENU_CLAIM";
// The first version whose launcher draws it; "-0" puts every 5.6.0 pre-release above it.
static NSString * const RowBotFirstMenuLauncher = @"5.6.0-0";
static NSTimeInterval const RowBotMenuClaimWait = 8.0;

static NSString *RowBotHomeDataDir(void) {
    NSString *envDataDir = [[[NSProcessInfo processInfo] environment] objectForKey:@"ROW_BOT_DATA_DIR"];
    if (envDataDir.length > 0) {
        return [envDataDir stringByExpandingTildeInPath];
    }
    return [NSHomeDirectory() stringByAppendingPathComponent:@".row-bot"];
}

// The install root R: state.json and staged versions.
static NSString *RowBotInstallRoot(void) {
    NSString *configured = [[[NSProcessInfo processInfo] environment] objectForKey:@"ROW_BOT_INSTALL_ROOT"];
    if (configured.length > 0) {
        return [configured stringByExpandingTildeInPath];
    }
    NSString *support = [NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, YES) firstObject];
    return [support stringByAppendingPathComponent:RowBotAppName];
}

static BOOL RowBotEnsureDirectory(NSString *path) {
    if (path.length == 0) {
        return NO;
    }
    NSError *error = nil;
    BOOL ok = [[NSFileManager defaultManager] createDirectoryAtPath:path
                                        withIntermediateDirectories:YES
                                                         attributes:nil
                                                              error:&error];
    return ok || error == nil;
}

static void RowBotLog(NSString *dataDir, NSString *format, ...) {
    if (dataDir.length == 0) {
        dataDir = RowBotHomeDataDir();
    }
    RowBotEnsureDirectory(dataDir);
    NSString *logPath = [dataDir stringByAppendingPathComponent:@"launcher-host.log"];

    va_list args;
    va_start(args, format);
    NSString *message = [[NSString alloc] initWithFormat:format arguments:args];
    va_end(args);

    NSDateFormatter *formatter = [[NSDateFormatter alloc] init];
    formatter.dateFormat = @"yyyy-MM-dd HH:mm:ss";
    NSString *line = [NSString stringWithFormat:@"%@ %@\n", [formatter stringFromDate:[NSDate date]], message];

    NSFileHandle *handle = [NSFileHandle fileHandleForWritingAtPath:logPath];
    if (!handle) {
        [line writeToFile:logPath atomically:YES encoding:NSUTF8StringEncoding error:nil];
        return;
    }
    @try {
        [handle seekToEndOfFile];
        [handle writeData:[line dataUsingEncoding:NSUTF8StringEncoding]];
    } @catch (__unused NSException *exception) {
    } @finally {
        [handle closeFile];
    }
}

// How long the host waits for the launcher's claim; ROW_BOT_HOST_MENU_WAIT (seconds) shortens it for tests.
static NSTimeInterval RowBotMenuClaimWaitSeconds(void) {
    double seconds = [[[[NSProcessInfo processInfo] environment] objectForKey:@"ROW_BOT_HOST_MENU_WAIT"] doubleValue];
    if (seconds <= 0) {
        seconds = RowBotMenuClaimWait;
    }
    return MIN(30.0, MAX(0.5, seconds));
}

static NSDictionary *RowBotReadJSONFile(NSString *path) {
    NSData *data = [NSData dataWithContentsOfFile:path];
    if (!data) {
        return nil;
    }
    NSError *error = nil;
    id json = [NSJSONSerialization JSONObjectWithData:data options:NSJSONReadingMutableContainers error:&error];
    if (![json isKindOfClass:[NSDictionary class]]) {
        return nil;
    }
    return (NSDictionary *)json;
}

static NSInteger RowBotIntegerValue(id value) {
    if ([value respondsToSelector:@selector(integerValue)]) {
        return [value integerValue];
    }
    return 0;
}

// -- Versions and state.json (src/row_bot/install_layout.py) ----------------

// A version folder name: [0-9A-Za-z][0-9A-Za-z._+-]{0,63}, no "..".
static BOOL RowBotIsVersionName(id value) {
    if (![value isKindOfClass:[NSString class]]) {
        return NO;
    }
    NSString *name = (NSString *)value;
    if ([name containsString:@".."]) {
        return NO;
    }
    NSRegularExpression *pattern = [NSRegularExpression regularExpressionWithPattern:@"^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$"
                                                                             options:0
                                                                               error:nil];
    return [pattern numberOfMatchesInString:name options:0 range:NSMakeRange(0, name.length)] == 1;
}

// Whether HOME (a version's python folder) has the library `--run-python` loads.
static BOOL RowBotHasPythonLibrary(NSString *home) {
    NSString *pattern = [home stringByAppendingPathComponent:@"lib/libpython3.*.dylib"];
    glob_t found = {0};
    BOOL has = glob(pattern.fileSystemRepresentation, 0, NULL, &found) == 0 && found.gl_pathc > 0;
    globfree(&found);
    return has;
}

static NSString *RowBotVersionOrNil(id value) {
    return RowBotIsVersionName(value) ? (NSString *)value : nil;
}

// 5.2.10 > 5.2.9, and a release beats its pre-releases (5.2.0 > 5.2.0-rc.1).
static NSComparisonResult RowBotCompareVersions(NSString *left, NSString *right) {
    NSString *(^release)(NSString *) = ^NSString *(NSString *value) {
        NSRange range = [value rangeOfString:@"^[0-9]+(\\.[0-9]+)*" options:NSRegularExpressionSearch];
        return range.location == NSNotFound ? @"" : [value substringWithRange:range];
    };
    NSString *leftRelease = release(left), *rightRelease = release(right);
    NSArray<NSString *> *leftParts = [leftRelease componentsSeparatedByString:@"."];
    NSArray<NSString *> *rightParts = [rightRelease componentsSeparatedByString:@"."];
    NSUInteger count = MAX(leftParts.count, rightParts.count);
    for (NSUInteger index = 0; index < count; index++) {
        NSInteger a = index < leftParts.count ? leftParts[index].integerValue : 0;
        NSInteger b = index < rightParts.count ? rightParts[index].integerValue : 0;
        if (a != b) {
            return a < b ? NSOrderedAscending : NSOrderedDescending;
        }
    }
    NSString *leftSuffix = [[left substringFromIndex:leftRelease.length] componentsSeparatedByString:@"+"].firstObject;
    NSString *rightSuffix = [[right substringFromIndex:rightRelease.length] componentsSeparatedByString:@"+"].firstObject;
    if ([leftSuffix isEqualToString:rightSuffix]) {
        return NSOrderedSame;
    }
    if (leftSuffix.length == 0 || rightSuffix.length == 0) {
        return leftSuffix.length == 0 ? NSOrderedDescending : NSOrderedAscending;
    }
    return [leftSuffix compare:rightSuffix options:NSNumericSearch];
}

static NSString *RowBotNowISO(void) {
    NSISO8601DateFormatter *formatter = [[NSISO8601DateFormatter alloc] init];
    return [formatter stringFromDate:[NSDate date]];
}

static NSString *RowBotStatePath(void) {
    return [RowBotInstallRoot() stringByAppendingPathComponent:@"state.json"];
}

static NSMutableDictionary *RowBotReadState(void) {
    NSMutableDictionary *state = (NSMutableDictionary *)RowBotReadJSONFile(RowBotStatePath());
    if (![state isKindOfClass:[NSMutableDictionary class]] || RowBotIntegerValue(state[@"schema"]) != 1 ||
        !RowBotIsVersionName(state[@"active"])) {
        return nil;
    }
    return state;
}

// atomically:YES writes a temporary file and renames it over state.json.
static BOOL RowBotWriteState(NSDictionary *state) {
    RowBotEnsureDirectory(RowBotInstallRoot());
    NSData *data = [NSJSONSerialization dataWithJSONObject:state
                                                   options:NSJSONWritingPrettyPrinted | NSJSONWritingSortedKeys
                                                     error:nil];
    return data != nil && [data writeToFile:RowBotStatePath() atomically:YES];
}

static NSMutableDictionary *RowBotNewState(NSString *active) {
    return [@{@"schema": @1, @"active": active, @"previous": [NSNull null], @"ready": [NSNull null],
              @"pending_verification": @NO, @"unverified_launches": @0, @"last_rollback": [NSNull null]} mutableCopy];
}

// Sends REQUEST and waits up to TIMEOUT: the body of a 2xx answer ("" when empty), else nil; *STATUS is the
// answer's status code (0 when none came).
static NSString *RowBotSend(NSURLRequest *request, NSTimeInterval timeout, NSInteger *status) {
    if (status) {
        *status = 0;
    }
    dispatch_semaphore_t semaphore = dispatch_semaphore_create(0);
    __block NSData *responseData = nil;
    __block NSHTTPURLResponse *httpResponse = nil;

    NSURLSessionConfiguration *config = [NSURLSessionConfiguration ephemeralSessionConfiguration];
    config.timeoutIntervalForRequest = timeout;
    config.timeoutIntervalForResource = timeout;
    NSURLSession *session = [NSURLSession sessionWithConfiguration:config];
    NSURLSessionDataTask *task = [session dataTaskWithRequest:request
                                            completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
        if (!error && [response isKindOfClass:[NSHTTPURLResponse class]]) {
            httpResponse = (NSHTTPURLResponse *)response;
            responseData = data;
        }
        dispatch_semaphore_signal(semaphore);
    }];
    [task resume];
    dispatch_time_t deadline = dispatch_time(DISPATCH_TIME_NOW, (int64_t)(timeout * NSEC_PER_SEC));
    if (dispatch_semaphore_wait(semaphore, deadline) != 0) {
        [task cancel];
        [session invalidateAndCancel];
        return nil;
    }
    [session finishTasksAndInvalidate];

    if (status && httpResponse) {
        *status = httpResponse.statusCode;
    }
    if (!httpResponse || httpResponse.statusCode < 200 || httpResponse.statusCode >= 300) {
        return nil;
    }
    if (!responseData) {
        return @"";
    }
    return [[NSString alloc] initWithData:responseData encoding:NSUTF8StringEncoding];
}

static NSString *RowBotGet(NSString *urlString, NSTimeInterval timeout) {
    NSURL *url = [NSURL URLWithString:urlString];
    if (!url) {
        return nil;
    }
    NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:url];
    request.timeoutInterval = timeout;
    return RowBotSend(request, timeout, NULL);
}

// Asks the Python launcher, on its control port, to do PATH with TOKEN (both from launcher_state.json, which only
// this account can read). It opens a signed-in window or tab, which only the launcher can make (R31). YES when
// it accepted.
static BOOL RowBotAskLauncher(NSInteger port, NSString *path, NSString *token) {
    if (port <= 0 || port > 65535 || ![token isKindOfClass:[NSString class]] || token.length == 0) {
        return NO;
    }
    NSURL *url = [NSURL URLWithString:[NSString stringWithFormat:@"http://127.0.0.1:%ld%@", (long)port, path]];
    if (!url) {
        return NO;
    }
    NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:url];
    request.HTTPMethod = @"POST";
    request.HTTPBody = [NSData data];
    request.timeoutInterval = 3.0;
    [request setValue:[@"Bearer " stringByAppendingString:token] forHTTPHeaderField:@"Authorization"];
    NSString *nonce = [[[NSUUID UUID] UUIDString] stringByReplacingOccurrencesOfString:@"-" withString:@""];
    [request setValue:nonce forHTTPHeaderField:@"X-Row-Bot-Control-Nonce"];
    NSInteger status = 0;
    RowBotSend(request, 3.0, &status);
    return status == 202;
}

// The folder a translocated app was opened from.
static NSString *RowBotOriginalBundlePath(NSString *path) {
    if (![path containsString:@"/AppTranslocation/"]) {
        return path;
    }
    void *security = dlopen("/System/Library/Frameworks/Security.framework/Security", RTLD_LAZY);
    CFURLRef (*originalForURL)(CFURLRef, CFErrorRef *) =
        security ? (CFURLRef (*)(CFURLRef, CFErrorRef *))dlsym(security, "SecTranslocateCreateOriginalPathForURL") : NULL;
    if (!originalForURL) {
        return path;
    }
    CFURLRef original = originalForURL((__bridge CFURLRef)[NSURL fileURLWithPath:path], NULL);
    return original ? [(__bridge_transfer NSURL *)original path] : path;
}

// -- Move to Applications: the decision and the copy ---------------------------
// Pure of any UI, so `row-bot --move-plan` and `row-bot --install-copy` run them
// as they are (tests/subsystem/installer/test_macos_move_to_applications.py).

typedef NS_ENUM(NSInteger, RowBotMovePlan) {
    RowBotMovePlanStay,             // nothing to offer: run where it is
    RowBotMovePlanAlreadyInstalled, // in an Applications folder, perhaps translocated: never move
    RowBotMovePlanOffer,            // from a download, a disk image, or translocated from elsewhere
};

static NSString *RowBotMovePlanName(RowBotMovePlan plan) {
    switch (plan) {
        case RowBotMovePlanAlreadyInstalled:
            return @"already_installed";
        case RowBotMovePlanOffer:
            return @"offer";
        default:
            return @"stay";
    }
}

static BOOL RowBotPathIsInside(NSString *path, NSString *folder) {
    while ([folder hasSuffix:@"/"]) {
        folder = [folder substringToIndex:folder.length - 1];
    }
    return folder.length > 0 && [path hasPrefix:[folder stringByAppendingString:@"/"]];
}

// bundlePath is where the app runs, originalPath where the person put it
// (RowBotOriginalBundlePath: the same unless macOS translocated it). An app the
// person already put in /Applications or ~/Applications is installed: macOS
// translocates it while it keeps its quarantine (a copy not made by Finder), and
// moving it would trash the very app it runs from (RM1). It runs as it is.
static RowBotMovePlan RowBotPlanMove(NSString *bundlePath, NSString *originalPath, NSString *home, BOOL readOnlyVolume) {
    for (NSString *applications in @[@"/Applications", [home stringByAppendingPathComponent:@"Applications"]]) {
        if (RowBotPathIsInside(originalPath, applications)) {
            return RowBotMovePlanAlreadyInstalled;
        }
    }
    if ([bundlePath containsString:@"/AppTranslocation/"] || readOnlyVolume ||
        RowBotPathIsInside(originalPath, [home stringByAppendingPathComponent:@"Downloads"])) {
        return RowBotMovePlanOffer;
    }
    return RowBotMovePlanStay;
}

static NSString *RowBotBundleString(NSString *bundle, NSString *key) {
    NSDictionary *info = [NSDictionary dictionaryWithContentsOfFile:[bundle stringByAppendingPathComponent:@"Contents/Info.plist"]];
    id value = info[key];
    return [value isKindOfClass:[NSString class]] ? value : nil;
}

// The code signature of a bundle checked in full, its sealed resources included.
static OSStatus RowBotSignatureStatus(NSString *bundle) {
    SecStaticCodeRef code = NULL;
    OSStatus status = SecStaticCodeCreateWithPath((__bridge CFURLRef)[NSURL fileURLWithPath:bundle], kSecCSDefaultFlags, &code);
    if (status != errSecSuccess) {
        return status;
    }
    status = SecStaticCodeCheckValidity(code, kSecCSDefaultFlags, NULL);
    CFRelease(code);
    return status;
}

// Why a copy may not replace the installed app, or nil when it may: it must be
// Row-Bot at the running version with a valid signature. An unsigned or ad hoc
// build (a local or CI build) has none; its copy must check exactly as it does.
static NSString *RowBotCopyProblem(NSString *copy, NSString *source, NSString *version) {
    NSString *identifier = RowBotBundleString(copy, @"CFBundleIdentifier");
    if (![identifier isEqualToString:RowBotBundleIdentifier]) {
        return [NSString stringWithFormat:@"bundle id %@", identifier ?: @"missing"];
    }
    NSString *copied = RowBotBundleString(copy, @"CFBundleShortVersionString");
    if (version.length == 0 || ![copied isEqualToString:version]) {
        return [NSString stringWithFormat:@"version %@, expected %@", copied ?: @"missing", version ?: @"missing"];
    }
    OSStatus status = RowBotSignatureStatus(copy);
    if (status == errSecSuccess) {
        RowBotLog(nil, @"copy_verified signature=valid");
        return nil;
    }
    OSStatus sourceStatus = RowBotSignatureStatus(source);
    if (status == sourceStatus) {
        RowBotLog(nil, @"copy_verified signature=as_source status=%d", (int)status);
        return nil;
    }
    return [NSString stringWithFormat:@"signature status %d, the app it came from %d", (int)status, (int)sourceStatus];
}

static NSString *RowBotMoveFailed(NSString *step, NSString *reason, NSString **problem) {
    RowBotLog(nil, @"move_failed step=%@ reason=%@", step, reason);
    if (problem) {
        *problem = [NSString stringWithFormat:@"%@: %@", step, reason];
    }
    return nil;
}

// The program a process runs, where its file is now; nil when it is gone or isn't this person's.
static NSString *RowBotProgramOf(pid_t pid) {
    char path[PROC_PIDPATHINFO_MAXSIZE];
    int length = pid > 0 ? proc_pidpath(pid, path, sizeof(path)) : 0;
    return length > 0 ? [[NSFileManager defaultManager] stringWithFileSystemRepresentation:path length:(NSUInteger)length] : nil;
}

// When a process started, as macOS keeps it; nil when it is gone. launcher.py writes the same words down
// (_start_macos_keeps), and they are only ever compared as they are: setting the clock changes neither.
static NSString *RowBotStartOf(pid_t pid) {
    struct proc_bsdinfo info;
    if (pid <= 0 || proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, sizeof(info)) != (int)sizeof(info)) {
        return nil;
    }
    return [NSString stringWithFormat:@"%llu.%06llu", info.pbi_start_tvsec, info.pbi_start_tvusec];
}

static BOOL RowBotIsUnder(NSString *path, NSString *folder) {
    char real[PATH_MAX];
    NSString *resolved = realpath(folder.fileSystemRepresentation, real) ? @(real) : folder;
    return [path hasPrefix:[resolved stringByAppendingString:@"/"]];
}

// Whether any program runs from folder.
static BOOL RowBotRunsFrom(NSString *folder) {
    int count = proc_listallpids(NULL, 0);
    if (count <= 0) {
        return YES;  // Not known: folder is kept.
    }
    // Room for the ones started meanwhile.
    NSMutableData *pids = [NSMutableData dataWithLength:(NSUInteger)(count + 256) * sizeof(pid_t)];
    count = proc_listallpids(pids.mutableBytes, (int)pids.length);
    const pid_t *found = pids.bytes;
    for (int index = 0; index < count; index++) {
        if (RowBotIsUnder(RowBotProgramOf(found[index]), folder)) {
            return YES;
        }
    }
    return NO;
}

// Puts a copy of source in folder as Row-Bot.app: copied under a hidden name in
// folder, verified, then swapped in with one rename (renamex_np RENAME_SWAP, or
// RENAME_EXCL when there is none yet), so Row-Bot.app is at every moment either
// the app that was there or the verified copy. Returns the installed path; on
// failure nil with *problem set, and whatever was at Row-Bot.app is untouched.
// On success *displaced is the app it replaced, now under the hidden name, for
// the caller to trash, or nil.
static NSString *RowBotInstallCopy(NSString *source, NSString *folder, NSString *version,
                                   NSString **displaced, NSString **problem) {
    if (displaced) {
        *displaced = nil;
    }
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *destination = [folder stringByAppendingPathComponent:@"Row-Bot.app"];
    NSString *staging = [folder stringByAppendingPathComponent:
                         [NSString stringWithFormat:@".Row-Bot-%@.app", [[NSUUID UUID] UUIDString]]];
    NSError *error = nil;
    if (![fm copyItemAtPath:source toPath:staging error:&error]) {
        [fm removeItemAtPath:staging error:nil];
        return RowBotMoveFailed(@"copy", error.localizedDescription ?: @"unknown error", problem);
    }
    RowBotLog(nil, @"copied from=%@ to=%@", source, staging);
    // Moved by the person's choice: no new Gatekeeper check or translocation.
    NSTask *xattr = [NSTask launchedTaskWithExecutableURL:[NSURL fileURLWithPath:@"/usr/bin/xattr"]
                                                arguments:@[@"-d", @"-r", @"com.apple.quarantine", staging]
                                                    error:nil
                                       terminationHandler:nil];
    [xattr waitUntilExit];
    NSString *invalid = RowBotCopyProblem(staging, source, version);
    if (invalid) {
        [fm removeItemAtPath:staging error:nil];
        return RowBotMoveFailed(@"verify", invalid, problem);
    }
    BOOL replacing = [fm attributesOfItemAtPath:destination error:nil] != nil;
    if (renamex_np(staging.fileSystemRepresentation, destination.fileSystemRepresentation,
                   replacing ? RENAME_SWAP : RENAME_EXCL) != 0) {
        NSString *reason = [NSString stringWithUTF8String:strerror(errno)];
        [fm removeItemAtPath:staging error:nil];
        return RowBotMoveFailed(@"swap", reason, problem);
    }
    if (displaced && replacing) {
        *displaced = staging;
    }
    RowBotLog(nil, @"swapped to=%@ replaced=%@", destination, replacing ? @"yes" : @"no");
    return destination;
}

@interface RowBotHost : NSObject <NSApplicationDelegate, NSMenuDelegate>
@property(nonatomic, strong) NSStatusItem *statusItem;
@property(nonatomic, strong) NSMenuItem *updateItem;
@property(nonatomic, assign) BOOL restartForUpdate;
@property(nonatomic, strong) NSTask *pythonTask;
@property(nonatomic, copy) NSString *seedDir;
@property(nonatomic, copy) NSString *seedVersion;
@property(nonatomic, copy) NSString *versionDir;
@property(nonatomic, copy) NSString *activeVersion;
@property(nonatomic, copy) NSArray<NSString *> *launchArguments;
@property(nonatomic, assign) BOOL argumentsGiven;
// A row-bot:// install link (EC-M1) that came before the launcher started: the first launch opens it.
@property(nonatomic, copy) NSString *pendingLink;
@property(nonatomic, assign) BOOL finishedLaunching;
@property(nonatomic, copy) NSString *dataDir;
@property(nonatomic, copy) NSString *launcherStatePath;
@property(nonatomic, assign) BOOL quitting;
@property(nonatomic, assign) NSInteger quickRelaunches;
@property(nonatomic, assign) NSInteger errorRelaunches;
@property(nonatomic, strong) NSDate *launchedAt;
@property(nonatomic, strong) dispatch_source_t termSource;
// The running launcher's claim file when it was asked to draw the menu-bar item, and the timer that watches it.
@property(nonatomic, copy) NSString *menuClaimPath;
@property(nonatomic, strong) NSTimer *menuWatch;
@end

@implementation RowBotHost

- (instancetype)init {
    self = [super init];
    if (!self) {
        return nil;
    }

    NSBundle *bundle = [NSBundle mainBundle];
    self.seedDir = bundle.resourcePath ?: @"";
    NSString *bundleVersion = [bundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"];
    self.seedVersion = RowBotIsVersionName(bundleVersion) ? bundleVersion : @"0";
    self.versionDir = self.seedDir;
    self.activeVersion = self.seedVersion;
    self.dataDir = RowBotHomeDataDir();
    self.launcherStatePath = [self.dataDir stringByAppendingPathComponent:RowBotLauncherStateFileName];

    // Arguments after "--" replace the default ones (smoke tests start a server this way). They keep --no-tray
    // unless they choose the tray or the server themselves: a launcher in tray mode draws a menu-bar item of its own
    // way beside the one drawn for this app, a second one (S13).
    NSArray<NSString *> *argv = [[NSProcessInfo processInfo] arguments];
    NSUInteger separator = [argv indexOfObject:@"--"];
    self.argumentsGiven = separator != NSNotFound;
    NSArray<NSString *> *given = self.argumentsGiven
        ? [argv subarrayWithRange:NSMakeRange(separator + 1, argv.count - separator - 1)]
        : nil;
    BOOL choosesMode = [given containsObject:@"--tray"] || [given containsObject:@"--no-tray"] ||
                       [given containsObject:@"--server"];
    self.launchArguments = !self.argumentsGiven ? @[@"--no-tray", @"--native"]
        : choosesMode ? given
        : [@[@"--no-tray"] arrayByAddingObjectsFromArray:given];
    return self;
}

- (NSString *)pythonIn:(NSString *)dir {
    return [dir stringByAppendingPathComponent:@"python/bin/python3"];
}

// Where a version's app/ and python/ are: the bundle for the seed version, else versions/<v>.
- (NSString *)folderForVersion:(NSString *)version {
    if (!RowBotIsVersionName(version)) {
        return nil;
    }
    if ([version isEqualToString:self.seedVersion]) {
        return self.seedDir;
    }
    NSString *folder = [[RowBotInstallRoot() stringByAppendingPathComponent:@"versions"] stringByAppendingPathComponent:version];
    NSFileManager *fm = [NSFileManager defaultManager];
    if ([fm isExecutableFileAtPath:[self pythonIn:folder]] &&
        [fm fileExistsAtPath:[folder stringByAppendingPathComponent:@"app/launcher.py"]]) {
        return folder;
    }
    return nil;
}

// The version prepareLaunch would start, a rollback included. Reads only, and is no launch.
- (NSString *)versionToStart {
    NSDictionary *state = RowBotReadState();
    NSString *active = RowBotVersionOrNil(state[@"active"]);
    if (!active || RowBotCompareVersions(self.seedVersion, active) == NSOrderedDescending || ![self folderForVersion:active]) {
        return self.seedVersion;
    }
    NSString *previous = RowBotVersionOrNil(state[@"previous"]);
    if ([state[@"pending_verification"] isEqual:@YES] &&
        RowBotIntegerValue(state[@"unverified_launches"]) >= RowBotMaxUnverifiedLaunches &&
        previous && ![previous isEqualToString:active] && [self folderForVersion:previous]) {
        return previous;
    }
    return active;
}

// Staged versions the bundle replaced are deleted in the background.
- (void)removeStagedVersionsUpTo:(NSString *)version {
    NSString *versions = [RowBotInstallRoot() stringByAppendingPathComponent:@"versions"];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_BACKGROUND, 0), ^{
        NSFileManager *fm = [NSFileManager defaultManager];
        for (NSString *name in [fm contentsOfDirectoryAtPath:versions error:nil] ?: @[]) {
            if (RowBotIsVersionName(name) && RowBotCompareVersions(name, version) != NSOrderedDescending) {
                NSString *folder = [versions stringByAppendingPathComponent:name];
                if (RowBotRunsFrom(folder)) {
                    // An earlier Row-Bot is still open; a later start deletes it (prepareLaunch).
                    RowBotLog(nil, @"kept_staged_version version=%@ reason=running", name);
                    continue;
                }
                [fm removeItemAtPath:folder error:nil];
                RowBotLog(nil, @"removed_staged_version version=%@", name);
            }
        }
    });
}

// The seed rule and the loop guard (install_layout.begin_launch), applied to every launch.
- (void)prepareLaunch {
    NSMutableDictionary *state = RowBotReadState();
    NSString *active = RowBotVersionOrNil(state[@"active"]);
    if (!state || RowBotCompareVersions(self.seedVersion, active) == NSOrderedDescending) {
        // No valid state, or a newer bundle (a dragged-in DMG): the bundle wins.
        RowBotLog(self.dataDir, @"seed_wins seed=%@ active=%@", self.seedVersion, active ?: @"none");
        state = RowBotNewState(self.seedVersion);
        RowBotWriteState(state);
        if (active) {
            [self removeStagedVersionsUpTo:self.seedVersion];
        }
        active = self.seedVersion;
    } else if (![self folderForVersion:active]) {
        RowBotLog(self.dataDir, @"active_missing active=%@ using_seed=%@", active, self.seedVersion);
        state = RowBotNewState(self.seedVersion);
        RowBotWriteState(state);
        active = self.seedVersion;
    } else if ([active isEqualToString:self.seedVersion] && !RowBotVersionOrNil(state[@"previous"])) {
        // What an earlier start kept because it still ran.
        [self removeStagedVersionsUpTo:self.seedVersion];
    }

    NSInteger launches = MAX(0, RowBotIntegerValue(state[@"unverified_launches"]));
    NSString *previous = RowBotVersionOrNil(state[@"previous"]);
    if (![state[@"pending_verification"] isEqual:@YES]) {
        if (launches > 0) {
            state[@"unverified_launches"] = @0;
            RowBotWriteState(state);
        }
    } else if (launches >= RowBotMaxUnverifiedLaunches && previous && ![previous isEqualToString:active] &&
               [self folderForVersion:previous]) {
        RowBotLog(self.dataDir, @"rollback from=%@ to=%@ launches=%ld", active, previous, (long)launches);
        NSDictionary *ready = state[@"ready"];
        if ([ready isKindOfClass:[NSDictionary class]] && [ready[@"version"] isEqual:active]) {
            state[@"ready"] = [NSNull null];
        }
        state[@"last_rollback"] = @{@"from": active, @"to": previous, @"at": RowBotNowISO(),
                                    @"reason": @"2 launches in a row did not become ready"};
        state[@"active"] = previous;
        state[@"previous"] = [NSNull null];
        state[@"pending_verification"] = @NO;
        state[@"unverified_launches"] = @0;
        RowBotWriteState(state);
        active = previous;
    } else {
        state[@"unverified_launches"] = @(launches + 1);
        RowBotWriteState(state);
    }
    self.activeVersion = active;
    self.versionDir = [self folderForVersion:active] ?: self.seedDir;
}

// After an exit (install_layout.relaunch_after_exit): always after 75; after an
// error exit of an unverified version only if the next launch can make
// progress, with another try or a rollback to a runnable previous.
- (BOOL)relaunchAfterExit:(NSString *)version code:(int)code {
    if (code == RowBotRelaunchExitCode) {
        return YES;
    }
    NSDictionary *state = RowBotReadState();
    if (code == 0 || ![state[@"pending_verification"] isEqual:@YES] || ![state[@"active"] isEqual:version]) {
        return NO;
    }
    NSString *previous = RowBotVersionOrNil(state[@"previous"]);
    return RowBotIntegerValue(state[@"unverified_launches"]) < RowBotMaxUnverifiedLaunches ||
           (previous && ![previous isEqualToString:version] && [self folderForVersion:previous]);
}

// SIGTERM stops the Python launcher (which stops its server and window) before the host exits.
- (void)handleTermination {
    signal(SIGTERM, SIG_IGN);
    self.termSource = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0, dispatch_get_main_queue());
    __weak RowBotHost *weakSelf = self;
    dispatch_source_set_event_handler(self.termSource, ^{
        RowBotHost *host = weakSelf;
        RowBotLog(host.dataDir, @"sigterm");
        host.quitting = YES;
        NSTask *task = host.pythonTask;
        if (task.running) {
            [task terminate];
        }
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            for (int waited = 0; task.running && waited < 120; waited++) {
                [NSThread sleepForTimeInterval:0.25];
            }
            exit(0);
        });
    });
    dispatch_resume(self.termSource);
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    (void)notification;
    RowBotEnsureDirectory(self.dataDir);
    [self handleTermination];
    [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
    if ([self offerMoveToApplications]) {
        return;
    }
    // No menu-bar item yet: the launcher draws it, or this app does (launchPrimary).
    RowBotLog(self.dataDir, @"host_started bundle=%@ seed=%@ root=%@",
              [[NSBundle mainBundle] bundlePath], self.seedVersion, RowBotInstallRoot());
    self.finishedLaunching = YES;
    [self startPrimaryLauncherIfNeeded];
}

// row-bot:// install links (EC-M1): a web page's "Add to Row-Bot". The launcher checks the link and opens Add from
// link or file, filled in, for the person to look up and review; nothing runs from a link. Only the first
// row-bot:// address is taken, and it goes to the launcher as one argument.
- (void)application:(NSApplication *)application openURLs:(NSArray<NSURL *> *)urls {
    (void)application;
    NSString *link = nil;
    for (NSURL *url in urls) {
        if (url.scheme && [url.scheme caseInsensitiveCompare:@"row-bot"] == NSOrderedSame) {
            link = url.absoluteString;
            break;
        }
    }
    if (link.length == 0) {
        return;
    }
    if (link.length > 4096) {
        // Longer than any link Row-Bot opens: the launcher refuses it and says so.
        link = @"row-bot://";
    }
    RowBotLog(self.dataDir, @"install_link_opened");
    if (self.pythonTask && self.pythonTask.running) {
        // A second start, as from a shortcut: it hands the link to the running launcher (waiting while it starts).
        [self startPythonLauncherWithArguments:@[@"--open-link", link]];
        return;
    }
    self.pendingLink = link;
    if (self.finishedLaunching) {
        [self startPrimaryLauncherIfNeeded];
    }
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)sender {
    (void)sender;
    return NO;
}

// Opening Row-Bot again while it runs (Finder, Spotlight, the Dock) shows it (B382).
- (BOOL)applicationShouldHandleReopen:(NSApplication *)sender hasVisibleWindows:(BOOL)flag {
    (void)sender;
    (void)flag;
    RowBotLog(self.dataDir, @"reopen");
    [self openRowBot:nil];
    return NO;
}

// macOS quitting the app (System Settings' "Quit & Reopen", logging out) stops
// the Python launcher first, which stops the server and the window: quitting
// only this host would leave them running without it (B382).
- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
    (void)sender;
    NSTask *task = self.pythonTask;
    if (!task.running) {
        return NSTerminateNow;
    }
    if (!self.quitting) {
        RowBotLog(self.dataDir, @"terminate_requested");
        self.quitting = YES;
        [self terminateWindowIfKnown];
        [task terminate];
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        for (int waited = 0; task.running && waited < 120; waited++) {
            [NSThread sleepForTimeInterval:0.25];
        }
        dispatch_async(dispatch_get_main_queue(), ^{
            [NSApp replyToApplicationShouldTerminate:YES];
        });
    });
    return NSTerminateLater;
}

// -- Move to Applications ---------------------------------------------------

- (BOOL)shouldOfferMoveToApplications {
    if (self.argumentsGiven || [[[NSProcessInfo processInfo] environment] objectForKey:@"ROW_BOT_NO_MOVE_TO_APPLICATIONS"] ||
        [[NSUserDefaults standardUserDefaults] boolForKey:RowBotSkipMoveDefaultsKey]) {
        return NO;
    }
    NSString *path = [[NSBundle mainBundle] bundlePath];
    NSString *original = RowBotOriginalBundlePath(path);
    NSNumber *readOnly = nil;
    [[NSURL fileURLWithPath:path] getResourceValue:&readOnly forKey:NSURLVolumeIsReadOnlyKey error:nil];
    RowBotMovePlan plan = RowBotPlanMove(path, original, NSHomeDirectory(), readOnly.boolValue);
    if (plan == RowBotMovePlanAlreadyInstalled && ![original isEqualToString:path]) {
        RowBotLog(self.dataDir, @"move_skipped_already_installed bundle=%@ original=%@", path, original);
    }
    return plan == RowBotMovePlanOffer;
}

// Whether the app at path is open: an app started from it, or this data folder's launcher running its files.
- (BOOL)isOpenFrom:(NSString *)path {
    for (NSRunningApplication *app in [NSRunningApplication runningApplicationsWithBundleIdentifier:RowBotBundleIdentifier]) {
        if (app.processIdentifier != getpid() && !app.terminated &&
            RowBotIsUnder(RowBotProgramOf(app.processIdentifier), path)) {
            return YES;
        }
    }
    pid_t launcher = (pid_t)RowBotIntegerValue([self launcherState][@"pid"]);
    return launcher > 1 && launcher != getpid() && RowBotIsUnder(RowBotProgramOf(launcher), path);
}

// Quits the Row-Bot open from path, as its own Quit does (this version's launcher asks it), and waits until its
// programs have ended. NO when it is still open then: nothing is ended by force, and a copy on another data folder
// isn't asked.
- (BOOL)closeRowBotAt:(NSString *)path {
    if (![self isOpenFrom:path]) {
        return YES;
    }
    RowBotLog(self.dataDir, @"closing_open_app path=%@", path);
    self.versionDir = self.seedDir;
    NSTask *quit = [self startPythonLauncherWithArguments:@[@"--quit"]];
    [quit waitUntilExit];
    int code = quit ? quit.terminationStatus : -1;
    // Its app ends a moment after its launcher.
    for (int waited = 0; code == 0 && waited < 60 && [self isOpenFrom:path]; waited++) {
        [NSThread sleepForTimeInterval:0.25];
    }
    BOOL open = [self isOpenFrom:path];
    RowBotLog(self.dataDir, @"open_app_%@ quit_code=%d", open ? @"still_open" : @"closed", code);
    return !open;
}

- (void)showError:(NSString *)message {
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = RowBotAppName;
    alert.informativeText = message;
    [alert runModal];
}

// Returns YES when Row-Bot was moved and started again from Applications.
- (BOOL)offerMoveToApplications {
    if (![self shouldOfferMoveToApplications]) {
        return NO;
    }
    NSString *source = [[NSBundle mainBundle] bundlePath];
    NSString *original = RowBotOriginalBundlePath(source);
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *applications = @"/Applications";
    if (![fm isWritableFileAtPath:applications]) {
        applications = [NSHomeDirectory() stringByAppendingPathComponent:@"Applications"];
    }
    NSString *installed = [applications stringByAppendingPathComponent:@"Row-Bot.app"];
    RowBotLog(self.dataDir, @"move_offered bundle=%@ original=%@", source, original);
    [NSApp activateIgnoringOtherApps:YES];
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = @"Move Row-Bot to your Applications folder?";
    alert.informativeText = @"Row-Bot is running from a download or a disk image. From Applications it starts "
                            @"from the same place every time and can keep itself up to date.";
    if ([self isOpenFrom:installed]) {
        alert.informativeText = @"Row-Bot is open from there. It closes first, which stops a reply, workflow or other "
                                @"work it is doing now. Your chats, memories and settings stay.";
    }
    [alert addButtonWithTitle:@"Move to Applications"];
    [alert addButtonWithTitle:@"Not Now"];
    alert.showsSuppressionButton = YES;
    alert.suppressionButton.title = @"Don't ask again";
    NSModalResponse response = [alert runModal];
    if (alert.suppressionButton.state == NSControlStateValueOn) {
        [[NSUserDefaults standardUserDefaults] setBool:YES forKey:RowBotSkipMoveDefaultsKey];
    }
    if (response != NSAlertFirstButtonReturn) {
        return NO;
    }

    RowBotEnsureDirectory(applications);
    while (![self closeRowBotAt:installed]) {
        NSAlert *open = [[NSAlert alloc] init];
        open.messageText = @"Row-Bot is still open";
        open.informativeText = @"Quit it from its icon in the menu bar, then choose Try Again. Nothing has changed yet.";
        [open addButtonWithTitle:@"Try Again"];
        [open addButtonWithTitle:@"Cancel"];
        if ([open runModal] != NSAlertFirstButtonReturn) {
            RowBotLog(self.dataDir, @"move_cancelled reason=still_open");
            return NO;
        }
    }
    // The app already in Applications is replaced only by a verified copy, and
    // trashed only once that copy is in its place.
    NSString *version = [[NSBundle mainBundle] objectForInfoDictionaryKey:@"CFBundleShortVersionString"];
    NSString *displaced = nil;
    NSString *destination = RowBotInstallCopy(source, applications, version, &displaced, NULL);
    if (!destination) {
        [self showError:[NSString stringWithFormat:@"Row-Bot couldn't move to %@, so it will keep running from "
                         @"where it is. Nothing in %@ was changed.", applications, applications]];
        return NO;
    }
    if (displaced && ![fm trashItemAtURL:[NSURL fileURLWithPath:displaced] resultingItemURL:nil error:nil]) {
        RowBotLog(self.dataDir, @"replaced_copy_not_trashed path=%@", displaced);
    }
    NSNumber *readOnly = nil;
    [[NSURL fileURLWithPath:original] getResourceValue:&readOnly forKey:NSURLVolumeIsReadOnlyKey error:nil];
    if (!readOnly.boolValue && ![original isEqualToString:destination]) {
        [fm trashItemAtURL:[NSURL fileURLWithPath:original] resultingItemURL:nil error:nil];
    }
    RowBotLog(self.dataDir, @"moved_to_applications from=%@ to=%@", original, destination);
    [NSTask launchedTaskWithExecutableURL:[NSURL fileURLWithPath:@"/usr/bin/open"]
                                arguments:@[@"-n", destination]
                                    error:nil
                       terminationHandler:nil];
    [NSApp terminate:nil];
    return YES;
}

// -- Tray -------------------------------------------------------------------

- (void)installStatusItem {
    self.statusItem = [[NSStatusBar systemStatusBar] statusItemWithLength:NSVariableStatusItemLength];
    self.statusItem.button.title = @"RB";
    self.statusItem.button.toolTip = RowBotAppName;
    self.statusItem.button.imagePosition = NSImageLeft;

    NSMenu *menu = [[NSMenu alloc] initWithTitle:RowBotAppName];
    NSMenuItem *openItem = [[NSMenuItem alloc] initWithTitle:@"Open Row-Bot"
                                                      action:@selector(openRowBot:)
                                               keyEquivalent:@""];
    openItem.target = self;
    [menu addItem:openItem];

    NSMenuItem *browserItem = [[NSMenuItem alloc] initWithTitle:@"Open in Browser"
                                                         action:@selector(openInBrowser:)
                                                  keyEquivalent:@""];
    browserItem.target = self;
    [menu addItem:browserItem];

    // Shown while a staged update waits in state.json (menuNeedsUpdate:).
    self.updateItem = [[NSMenuItem alloc] initWithTitle:@"Restart to Update"
                                                 action:@selector(restartToUpdate:)
                                          keyEquivalent:@""];
    self.updateItem.target = self;
    self.updateItem.hidden = YES;
    [menu addItem:self.updateItem];

    [menu addItem:[NSMenuItem separatorItem]];

    NSMenuItem *showBuddyItem = [[NSMenuItem alloc] initWithTitle:@"Show Buddy"
                                                           action:@selector(showBuddy:)
                                                    keyEquivalent:@""];
    showBuddyItem.target = self;
    [menu addItem:showBuddyItem];

    NSMenuItem *hideBuddyItem = [[NSMenuItem alloc] initWithTitle:@"Hide Buddy"
                                                           action:@selector(hideBuddy:)
                                                    keyEquivalent:@""];
    hideBuddyItem.target = self;
    [menu addItem:hideBuddyItem];

    [menu addItem:[NSMenuItem separatorItem]];

    NSMenuItem *quitItem = [[NSMenuItem alloc] initWithTitle:@"Quit"
                                                      action:@selector(quitRowBot:)
                                               keyEquivalent:@"q"];
    quitItem.target = self;
    [menu addItem:quitItem];

    menu.delegate = self;
    self.statusItem.menu = menu;
}

// -- Who draws the menu-bar item (S13) ----------------------------------------

// Whether this launch asks the launcher to draw the menu-bar item, and the claim file it gets. Never once this app
// drew its own (it keeps it), nor a launcher from before 5.6, nor one given --server or --tray, which draw none of
// this kind: for those this app draws its own at once.
- (NSString *)menuClaimForLaunch {
    [self forgetMenuClaim];
    if (self.statusItem) {
        return nil;
    }
    NSString *reason = nil;
    if (RowBotCompareVersions(self.activeVersion, RowBotFirstMenuLauncher) == NSOrderedAscending) {
        reason = @"old_launcher";
    } else if ([self.launchArguments containsObject:@"--server"] || [self.launchArguments containsObject:@"--tray"]) {
        reason = @"launcher_mode";
    }
    if (reason) {
        [self takeMenuBecause:reason];
        return nil;
    }
    // A new name each launch; "launcher-*" keeps it out of backups and restores (profile_restore.LOCAL_NAMES).
    NSString *name = [NSString stringWithFormat:@"launcher-menu-%@.claim", [[NSUUID UUID] UUIDString]];
    self.menuClaimPath = [self.dataDir stringByAppendingPathComponent:name];
    return self.menuClaimPath;
}

// The claim of a launcher that has ended: its file goes, and nothing watches it any more.
- (void)forgetMenuClaim {
    [self.menuWatch invalidate];
    self.menuWatch = nil;
    if (self.menuClaimPath) {
        [[NSFileManager defaultManager] removeItemAtPath:self.menuClaimPath error:nil];
    }
    self.menuClaimPath = nil;
}

// Whether the running launcher drew the menu-bar item: its claim file is there, and this app drew none.
- (BOOL)launcherHasMenu {
    return !self.statusItem && self.menuClaimPath != nil &&
           [[NSFileManager defaultManager] fileExistsAtPath:self.menuClaimPath];
}

- (BOOL)isWatchingClaim:(NSString *)claim of:(NSTask *)task {
    return task != nil && self.pythonTask == task && task.running && !self.statusItem &&
           [self.menuClaimPath isEqualToString:claim];
}

// Waits for the launcher's claim: there in time, the launcher draws the item; not there by then, this app does.
- (void)watchMenuClaimOf:(NSTask *)task {
    NSString *claim = self.menuClaimPath;
    NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:RowBotMenuClaimWaitSeconds()];
    __weak RowBotHost *weakSelf = self;
    self.menuWatch = [NSTimer scheduledTimerWithTimeInterval:0.2 repeats:YES block:^(NSTimer *timer) {
        RowBotHost *host = weakSelf;
        if (![host isWatchingClaim:claim of:task]) {
            [timer invalidate];
            return;
        }
        if ([[NSFileManager defaultManager] fileExistsAtPath:claim]) {
            [timer invalidate];
            RowBotLog(host.dataDir, @"menu_bar owner=launcher version=%@ pid=%d", host.activeVersion,
                      task.processIdentifier);
            [host watchClaimedMenu:claim of:task];
        } else if ([deadline timeIntervalSinceNow] <= 0) {
            [timer invalidate];
            [host takeMenuBecause:@"no_answer"];
        }
    }];
}

// While the launcher has the item: its claim file gone means it couldn't draw it after all, and this app does.
- (void)watchClaimedMenu:(NSString *)claim of:(NSTask *)task {
    __weak RowBotHost *weakSelf = self;
    self.menuWatch = [NSTimer scheduledTimerWithTimeInterval:2.0 repeats:YES block:^(NSTimer *timer) {
        RowBotHost *host = weakSelf;
        if (![host isWatchingClaim:claim of:task]) {
            [timer invalidate];
            return;
        }
        if (![[NSFileManager defaultManager] fileExistsAtPath:claim]) {
            [timer invalidate];
            [host takeMenuBecause:@"launcher_gave_back"];
        }
    }];
    self.menuWatch.tolerance = 0.5;
}

// This app draws its own menu-bar item, as before 5.6, unless the launcher claimed it first. Once drawn it stays for
// the rest of this app's run and no later launch is asked: there is never a second item.
- (void)takeMenuBecause:(NSString *)reason {
    if (self.statusItem) {
        return;
    }
    NSString *claim = self.menuClaimPath;
    if (claim) {
        int fd = open(claim.fileSystemRepresentation, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (fd < 0 && errno == EEXIST) {
            RowBotLog(self.dataDir, @"menu_bar owner=launcher version=%@ pid=%d", self.activeVersion,
                      self.pythonTask.processIdentifier);
            [self watchClaimedMenu:claim of:self.pythonTask];
            return;
        }
        if (fd >= 0) {
            ssize_t written = write(fd, "host\n", 5);
            (void)written;
            close(fd);
        }
    }
    [self installStatusItem];
    RowBotLog(self.dataDir, @"menu_bar owner=host reason=%@", reason);
}

// A launcher that ends for good: one that drew the menu-bar item and ended normally was quit, so this app quits too;
// otherwise this app draws its own item, so Row-Bot can be opened or quit from the menu bar again.
- (void)launcherEnded:(int)code hadMenu:(BOOL)hadMenu {
    if (hadMenu && code == 0) {
        RowBotLog(self.dataDir, @"launcher_quit host_follows");
        self.quitting = YES;
        [NSApp terminate:nil];
        return;
    }
    [self takeMenuBecause:@"launcher_ended"];
}

// The version a background update staged and marked ready, if it can start.
- (NSString *)readyUpdate {
    NSDictionary *state = RowBotReadState();
    NSDictionary *ready = state[@"ready"];
    if (![ready isKindOfClass:[NSDictionary class]]) {
        return nil;
    }
    NSString *version = RowBotVersionOrNil(ready[@"version"]);
    if (!version || [version isEqualToString:RowBotVersionOrNil(state[@"active"]) ?: @""] ||
        [version isEqualToString:self.seedVersion] || ![self folderForVersion:version]) {
        return nil;
    }
    return version;
}

- (void)menuNeedsUpdate:(NSMenu *)menu {
    (void)menu;
    NSString *ready = [self readyUpdate];
    self.updateItem.hidden = ready == nil;
    self.updateItem.title = ready ? [NSString stringWithFormat:@"Restart to Update (%@)", ready] : @"Restart to Update";
}

// The Python launcher switches state.json to the ready version as it quits
// (updates.switcher.apply_on_quit); the host then starts the new active version.
- (void)restartToUpdate:(id)sender {
    (void)sender;
    NSString *ready = [self readyUpdate];
    if (!ready) {
        return;
    }
    RowBotLog(self.dataDir, @"restart_to_update version=%@", ready);
    if (self.pythonTask && self.pythonTask.running) {
        self.restartForUpdate = YES;
        [self terminateWindowIfKnown];
        [self.pythonTask terminate];
        return;
    }
    NSMutableDictionary *state = RowBotReadState();
    if (state) {
        // As updates.switcher records a switch, so a rollback can be told apart.
        state[@"switched_from"] = state[@"active"] ?: [NSNull null];
        state[@"switched_to"] = ready;
        state[@"switched_at"] = RowBotNowISO();
        state[@"previous"] = state[@"active"] ?: [NSNull null];
        state[@"active"] = ready;
        state[@"ready"] = [NSNull null];
        state[@"pending_verification"] = @YES;
        state[@"unverified_launches"] = @0;
        RowBotWriteState(state);
    }
    [self recordRestartReason];
    [self launchPrimary];
}

// As updates.switcher records it: the next start was caused by Row-Bot, so
// goals left working carry on by themselves (decision D4).
- (void)recordRestartReason {
    NSMutableDictionary *state = RowBotReadState();
    NSString *active = state[@"active"];
    if (!state || ![active isKindOfClass:[NSString class]]) {
        return;
    }
    state[@"restart_reason"] = @{@"reason": @"update", @"version": active, @"at": RowBotNowISO()};
    RowBotWriteState(state);
}

// launcher_state.json in the data folder, written by the Python launcher.
- (NSDictionary *)launcherState {
    NSDictionary *state = RowBotReadJSONFile(self.launcherStatePath);
    if (![state isKindOfClass:[NSDictionary class]]) {
        return nil;
    }
    NSString *app = [state objectForKey:@"app"];
    if (app.length > 0 && ![[app lowercaseString] isEqualToString:RowBotPingId]) {
        return nil;
    }
    return state;
}

// launcher_state.json while the launcher that wrote it still runs: its port and tokens are this profile's (R31).
- (NSDictionary *)liveLauncherState {
    NSDictionary *state = [self launcherState];
    NSInteger pid = RowBotIntegerValue([state objectForKey:@"pid"]);
    if (pid <= 1 || (kill((pid_t)pid, 0) != 0 && errno != EPERM)) {
        return nil;
    }
    return state;
}

- (NSInteger)activeControlPort {
    return RowBotIntegerValue([[self liveLauncherState] objectForKey:@"window_control_port"]);
}

// Asks the running launcher to open its window or a signed-in browser tab; YES when it accepted.
- (BOOL)askLauncher:(NSString *)path {
    NSDictionary *state = [self liveLauncherState];
    BOOL accepted = RowBotAskLauncher(RowBotIntegerValue([state objectForKey:@"control_port"]), path,
                                      [state objectForKey:@"open_token"]);
    RowBotLog(self.dataDir, @"ask_launcher path=%@ accepted=%d", path, accepted);
    return accepted;
}

// The process launcher_state.json names as KEY, if it is certainly still that one: it started when the launcher wrote
// down, and runs from this app or an installed version. Else 0: macOS gives numbers out again, and the file can be from
// before a crash or a restart of the Mac.
- (pid_t)ownProcess:(NSString *)key {
    NSDictionary *state = [self launcherState];
    pid_t pid = (pid_t)RowBotIntegerValue([state objectForKey:key]);
    NSString *start = [state objectForKey:[key stringByAppendingString:@"_start"]];
    if (pid <= 1 || pid == getpid() || ![start isKindOfClass:[NSString class]] ||
        ![start isEqual:RowBotStartOf(pid)]) {
        return 0;
    }
    NSString *program = RowBotProgramOf(pid);
    return RowBotIsUnder(program, [[NSBundle mainBundle] bundlePath]) || RowBotIsUnder(program, RowBotInstallRoot())
               ? pid : 0;
}

// -- Starting Python --------------------------------------------------------

- (NSMutableDictionary *)launcherEnvironment {
    NSMutableDictionary *env = [[[NSProcessInfo processInfo] environment] mutableCopy];
    [env setObject:RowBotInstallRoot() forKey:@"ROW_BOT_INSTALL_ROOT"];
    [env setObject:@"1" forKey:@"PYTHONNOUSERSITE"];
    [env setObject:@"utf-8" forKey:@"PYTHONIOENCODING"];
    [env setObject:@"1" forKey:@"PYTHONDONTWRITEBYTECODE"];
    [env setObject:@"1" forKey:@"ROW_BOT_NATIVE_TRAY_HOST"];
    [env removeObjectForKey:RowBotMenuClaimEnv];  // Only launchPrimary asks, and only its own launcher.
    // The launcher runs the window and the splash with this, as Row-Bot (B385).
    [env setObject:[[NSBundle mainBundle] executablePath] forKey:@"ROW_BOT_HOST_EXECUTABLE"];
    // Python starts in the app folder: launcher.py counts the paths the person types from the folder Row-Bot
    // was started from (H1: a headless `run` worked inside the install).
    NSString *startDir = [[NSFileManager defaultManager] currentDirectoryPath];
    if (startDir.length && !env[@"ROW_BOT_START_DIR"]) [env setObject:startDir forKey:@"ROW_BOT_START_DIR"];

    NSString *bundledBrowsers = [self.versionDir stringByAppendingPathComponent:@"python/playwright-browsers"];
    BOOL isDir = NO;
    if ([[NSFileManager defaultManager] fileExistsAtPath:bundledBrowsers isDirectory:&isDir] && isDir) {
        [env setObject:bundledBrowsers forKey:@"PLAYWRIGHT_BROWSERS_PATH"];
    } else {
        [env setObject:[self.dataDir stringByAppendingPathComponent:@"playwright-browsers"]
                forKey:@"PLAYWRIGHT_BROWSERS_PATH"];
    }
    return env;
}

- (NSTask *)startPythonLauncherWithArguments:(NSArray<NSString *> *)arguments {
    return [self startPythonLauncherWithArguments:arguments menuClaim:nil];
}

// CLAIM, when set, asks the launcher to draw the menu-bar item (S13).
- (NSTask *)startPythonLauncherWithArguments:(NSArray<NSString *> *)arguments menuClaim:(NSString *)claim {
    NSString *python = [self pythonIn:self.versionDir];
    NSString *appDir = [self.versionDir stringByAppendingPathComponent:@"app"];
    NSString *launcher = [appDir stringByAppendingPathComponent:@"launcher.py"];
    if (![[NSFileManager defaultManager] isExecutableFileAtPath:python]) {
        RowBotLog(self.dataDir, @"missing_python path=%@", python);
        return nil;
    }
    if (![[NSFileManager defaultManager] fileExistsAtPath:launcher]) {
        RowBotLog(self.dataDir, @"missing_launcher path=%@", launcher);
        return nil;
    }

    NSTask *task = [[NSTask alloc] init];
    NSString *home = [self.versionDir stringByAppendingPathComponent:@"python"];
    // A launcher that draws the menu-bar item runs as Row-Bot (--run-python, B385): macOS names the item by its
    // process, and the interpreter run directly is "python3" there (System Settings > Menu Bar listed it so).
    BOOL asRowBot = claim != nil && RowBotHasPythonLibrary(home);
    if (asRowBot) {
        task.executableURL = [NSURL fileURLWithPath:[[NSBundle mainBundle] executablePath]];
        task.arguments = [@[@"--run-python", home, launcher] arrayByAddingObjectsFromArray:arguments];
    } else {
        task.executableURL = [NSURL fileURLWithPath:python];
        task.arguments = [@[launcher] arrayByAddingObjectsFromArray:arguments];
    }
    task.currentDirectoryURL = [NSURL fileURLWithPath:appDir];
    NSMutableDictionary *environment = [self launcherEnvironment];
    if (claim) {
        [environment setObject:claim forKey:RowBotMenuClaimEnv];
    }
    task.environment = environment;
    if ([task.environment[@"PLAYWRIGHT_BROWSERS_PATH"] hasPrefix:self.dataDir]) {
        RowBotEnsureDirectory(task.environment[@"PLAYWRIGHT_BROWSERS_PATH"]);
    }

    NSError *error = nil;
    if (![task launchAndReturnError:&error]) {
        RowBotLog(self.dataDir, @"python_launch_failed error=%@", error.localizedDescription ?: @"unknown");
        return nil;
    }
    // An install link's address is never logged.
    NSMutableArray<NSString *> *logged = [arguments mutableCopy];
    NSUInteger linkAt = [logged indexOfObject:@"--open-link"];
    if (linkAt != NSNotFound && linkAt + 1 < logged.count) {
        logged[linkAt + 1] = @"<link>";
    }
    RowBotLog(self.dataDir, @"python_launched version=%@ pid=%d as=%@ args=%@", self.activeVersion,
              task.processIdentifier, asRowBot ? @"row-bot" : @"python", [logged componentsJoinedByString:@" "]);
    return task;
}

- (void)launchPrimary {
    [self prepareLaunch];
    self.launchedAt = [NSDate date];
    NSArray<NSString *> *arguments = self.launchArguments;
    if (self.pendingLink) {
        // Once: a relaunch (an update, a crash) starts on Home.
        arguments = [arguments arrayByAddingObjectsFromArray:@[@"--open-link", self.pendingLink]];
        self.pendingLink = nil;
    }
    NSString *claim = [self menuClaimForLaunch];
    NSTask *task = [self startPythonLauncherWithArguments:arguments menuClaim:claim];
    if (!task) {
        [self forgetMenuClaim];
        [self takeMenuBecause:@"launch_failed"];
        return;
    }
    self.pythonTask = task;
    NSString *version = self.activeVersion;
    __weak RowBotHost *weakSelf = self;
    task.terminationHandler = ^(NSTask *finished) {
        dispatch_async(dispatch_get_main_queue(), ^{
            [weakSelf launcherExited:finished version:version];
        });
    };
    if (claim) {
        RowBotLog(self.dataDir, @"menu_bar ask version=%@ pid=%d", version, task.processIdentifier);
        [self watchMenuClaimOf:task];
    }
}

// Whether this data folder's launcher, other than the one that ended, was started by another running Row-Bot app.
// One whose app is gone (B382) isn't: this app stays, as its menu-bar item.
- (BOOL)anotherAppHasTheLauncherAfter:(pid_t)ended {
    pid_t launcher = (pid_t)RowBotIntegerValue([self launcherState][@"pid"]);
    struct proc_bsdinfo info;
    if (launcher <= 1 || launcher == ended ||
        proc_pidinfo(launcher, PROC_PIDTBSDINFO, 0, &info, sizeof(info)) != (int)sizeof(info)) {
        return NO;
    }
    pid_t parent = (pid_t)info.pbi_ppid;
    return parent > 1 && parent != getpid() && [[RowBotProgramOf(parent) lastPathComponent] isEqualToString:@"row-bot"];
}

- (void)launcherExited:(NSTask *)task version:(NSString *)version {
    int code = task.terminationReason == NSTaskTerminationReasonUncaughtSignal ? 128 + task.terminationStatus
                                                                                : task.terminationStatus;
    RowBotLog(self.dataDir, @"launcher_exited version=%@ pid=%d code=%d", version, task.processIdentifier, code);
    if (task != self.pythonTask || self.quitting) {
        return;
    }
    BOOL hadMenu = [self launcherHasMenu];
    [self forgetMenuClaim];
    if (self.restartForUpdate) {
        self.restartForUpdate = NO;
        RowBotLog(self.dataDir, @"relaunching for update");
        [self recordRestartReason];
        [self launchPrimary];
        return;
    }
    if (code == 0 && [self anotherAppHasTheLauncherAfter:task.processIdentifier]) {
        // It showed the Row-Bot that was already open, which has its own menu-bar item: this app is done (U18).
        RowBotLog(self.dataDir, @"handed_over");
        [NSApp terminate:nil];
        return;
    }
    if (![self relaunchAfterExit:version code:code]) {
        [self launcherEnded:code hadMenu:hadMenu];
        return;
    }
    if (code == RowBotRelaunchExitCode) {
        self.errorRelaunches = 0;
        BOOL quick = [[NSDate date] timeIntervalSinceDate:self.launchedAt] < RowBotQuickRelaunch;
        self.quickRelaunches = quick ? self.quickRelaunches + 1 : 0;
        if (self.quickRelaunches >= RowBotMaxQuickRelaunches) {
            RowBotLog(self.dataDir, @"relaunch asked for %ld times within seconds; stopping", (long)self.quickRelaunches);
            [self launcherEnded:code hadMenu:hadMenu];
            return;
        }
    } else if (++self.errorRelaunches >= RowBotMaxErrorRelaunches) {
        // A safety net: the state rules alone stop after a rollback or two tries.
        RowBotLog(self.dataDir, @"stopped after %ld failed starts in a row", (long)self.errorRelaunches);
        [self launcherEnded:code hadMenu:hadMenu];
        return;
    }
    RowBotLog(self.dataDir, @"relaunching");
    [self launchPrimary];
}

// A Row-Bot that is still running (one quitting after its host went) is left to
// the Python launcher: it shows that one, or takes over once it has stopped (B382).
- (void)startPrimaryLauncherIfNeeded {
    if (self.pythonTask && self.pythonTask.running) {
        RowBotLog(self.dataDir, @"primary_launcher_already_running pid=%d", self.pythonTask.processIdentifier);
        return;
    }
    [self launchPrimary];
}

- (void)openRowBot:(id)sender {
    (void)sender;
    if ([self askLauncher:@"/v1/open-window"]) {
        return;
    }
    [self startPrimaryLauncherIfNeeded];
}

- (void)openInBrowser:(id)sender {
    (void)sender;
    if ([self askLauncher:@"/v1/open-browser"]) {
        return;
    }
    [self startPrimaryLauncherIfNeeded];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(2.0 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
        if (![self askLauncher:@"/v1/open-browser"]) {
            RowBotLog(self.dataDir, @"open_browser_retry_no_launcher");
        }
    });
}

- (BOOL)sendBuddyCommand:(NSString *)command {
    NSInteger controlPort = [self activeControlPort];
    if (controlPort <= 0) {
        return NO;
    }
    NSString *url = [NSString stringWithFormat:@"http://127.0.0.1:%ld/buddy/%@",
                     (long)controlPort, command ?: @""];
    NSString *body = RowBotGet(url, 1.5);
    return body.length > 0 && [[body lowercaseString] containsString:@"true"];
}

- (void)showBuddy:(id)sender {
    (void)sender;
    if ([self sendBuddyCommand:@"show"]) {
        return;
    }
    [self openRowBot:nil];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(2.0 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
        [self sendBuddyCommand:@"show"];
    });
}

- (void)hideBuddy:(id)sender {
    (void)sender;
    [self sendBuddyCommand:@"hide"];
}

// The launcher closes its window as it quits; this only closes it at once.
- (void)terminateWindowIfKnown {
    pid_t window = [self ownProcess:@"window_pid"];
    if (window > 0) {
        kill(window, SIGTERM);
        RowBotLog(self.dataDir, @"window_terminate_requested pid=%d", window);
    }
}

// Quit stops the whole app: this host's launcher (which stops the server and the
// window), or the launcher a host before this one left running (B382). The
// launcher clears launcher_state.json itself as it stops.
- (void)quitRowBot:(id)sender {
    (void)sender;
    RowBotLog(self.dataDir, @"quit_requested");
    self.quitting = YES;
    NSDictionary *other = [self liveLauncherState];
    [self terminateWindowIfKnown];
    if (self.pythonTask && self.pythonTask.running) {
        [self.pythonTask terminate];
    } else if (other) {
        [self quitOtherLauncher:other];
    }
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(2.0 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
        [[NSStatusBar systemStatusBar] removeStatusItem:self.statusItem];
        [NSApp terminate:nil];
    });
}

// The launcher in STATE, which this host didn't start. One that can't be told for certain (an older version's, or the
// app was moved or replaced while it ran) is asked to quit, with its own token, and never signalled.
- (void)quitOtherLauncher:(NSDictionary *)state {
    pid_t launcher = [self ownProcess:@"pid"];
    if (launcher > 0) {
        kill(launcher, SIGTERM);
        RowBotLog(self.dataDir, @"launcher_terminate_requested pid=%d", launcher);
        return;
    }
    BOOL accepted = RowBotAskLauncher(RowBotIntegerValue([state objectForKey:@"control_port"]), @"/v1/quit",
                                      [state objectForKey:@"quit_token"]);
    RowBotLog(self.dataDir, @"launcher_quit_asked accepted=%d", accepted);
}

@end

// row-bot --quit: asks the Row-Bot running on this data folder to quit (the launcher's own --quit, which waits
// until it has), and opens no menu-bar item of its own (R20). Exits with the launcher's code.
static int RowBotQuitCommand(void) {
    RowBotHost *host = [[RowBotHost alloc] init];
    NSString *active = RowBotVersionOrNil(RowBotReadState()[@"active"]);
    NSString *folder = active ? [host folderForVersion:active] : nil;
    host.versionDir = folder ?: host.seedDir;
    host.activeVersion = folder ? active : host.seedVersion;
    RowBotEnsureDirectory(host.dataDir);
    NSTask *task = [host startPythonLauncherWithArguments:@[@"--quit"]];
    if (!task) {
        fprintf(stderr, "row-bot: couldn't start the launcher to quit Row-Bot\n");
        return 1;
    }
    [task waitUntilExit];
    return task.terminationStatus;
}

// row-bot --version: prints the version that would start, writes nothing and opens nothing.
static int RowBotVersionCommand(void) {
    printf("%s %s\n", [RowBotAppName UTF8String], [[[[RowBotHost alloc] init] versionToStart] UTF8String]);
    return 0;
}

static BOOL RowBotIsOneOf(const char *word, const char *const *words) {
    size_t length = strcspn(word, "=");
    for (; *words; words++) {
        if (strlen(*words) == length && strncmp(word, *words, length) == 0) {
            return YES;
        }
    }
    return NO;
}

// The launcher's own commands for a terminal. Only these first words: macOS may add arguments of its own.
static const char *const RowBotLauncherCommands[] = {"run", "access", "plugins", "mcp", "--help", "-h", "--compact-chats",
                                                     "--restore-data", NULL};
// What the Mac app doesn't offer: it says so instead of opening the app.
static const char *const RowBotNotOnMac[] = {"--reset-db", "--reset-tasks-db", NULL};

// row-bot run ..., access, --help and the others: this program becomes the launcher of the version that would start, so
// the terminal's signals, input, output and exit code are the launcher's own. No app opens, and no launch is counted.
static int RowBotLauncherCommand(int argc, const char *argv[]) {
    RowBotHost *host = [[RowBotHost alloc] init];
    host.versionDir = [host folderForVersion:[host versionToStart]] ?: host.seedDir;
    NSString *python = [host pythonIn:host.versionDir];
    NSString *appDir = [host.versionDir stringByAppendingPathComponent:@"app"];
    NSDictionary<NSString *, NSString *> *environment = [host launcherEnvironment];
    for (NSString *name in environment) {
        setenv(name.UTF8String, environment[name].UTF8String, 1);
    }
    // execv hands on this program's own environment, so what launcherEnvironment leaves out goes here too: a menu
    // claim this program was given is only ever for launchPrimary's launcher, never a terminal command's (S13 c2).
    unsetenv(RowBotMenuClaimEnv.UTF8String);
    // The launcher's parent is now the terminal, not this app: it must not watch or end it as its host.
    unsetenv("ROW_BOT_NATIVE_TRAY_HOST");
    char **arguments = calloc((size_t)argc + 2, sizeof(char *));
    if (!arguments || chdir(appDir.fileSystemRepresentation) != 0) {
        fprintf(stderr, "row-bot: couldn't open %s: %s\n", appDir.fileSystemRepresentation, strerror(errno));
        return 1;
    }
    arguments[0] = strdup(python.fileSystemRepresentation);
    arguments[1] = strdup([appDir stringByAppendingPathComponent:@"launcher.py"].fileSystemRepresentation);
    for (int index = 1; index < argc; index++) {
        arguments[index + 1] = (char *)argv[index];
    }
    execv(arguments[0], arguments);
    fprintf(stderr, "row-bot: couldn't start %s: %s\n", arguments[0], strerror(errno));
    return 1;
}

// Whether a Row-Bot runs on this data folder: launcher.py holds this lock as long as it runs.
static BOOL RowBotIsRunningOn(NSString *dataDir) {
    int lock = open([dataDir stringByAppendingPathComponent:@"launcher.lock"].fileSystemRepresentation, O_RDONLY | O_CLOEXEC);
    if (lock < 0) {
        return NO;
    }
    BOOL running = flock(lock, LOCK_EX | LOCK_NB) != 0 && errno == EWOULDBLOCK;
    close(lock);
    return running;
}

static void RowBotNoticeSignal(int number) {
    (void)number;
}

// row-bot serve ...: the server without the app. This program stays as its parent, as Row-Bot.exe and the Linux
// wrapper do: it passes a stop on, starts it again after an update, goes back from one that doesn't start, and
// ends with its exit code. The launcher quits by itself when this program is gone (ROW_BOT_NATIVE_TRAY_HOST).
static int RowBotServeCommand(int argc, const char *argv[]) {
    RowBotHost *host = [[RowBotHost alloc] init];
    if (RowBotIsRunningOn(host.dataDir)) {
        return RowBotLauncherCommand(argc, argv);  // The launcher says so and ends: no launch to count.
    }
    NSArray<NSString *> *words = [[NSProcessInfo processInfo] arguments];
    NSArray<NSString *> *arguments = [words subarrayWithRange:NSMakeRange(1, words.count - 1)];

    // The server gets the first stop only: it closes in order, and a second one must not cut that short.
    dispatch_queue_t queue = dispatch_queue_create("ai.row-bot.serve", DISPATCH_QUEUE_SERIAL);
    static NSMutableArray<dispatch_source_t> *sources;  // Kept: a source nobody holds stops noticing.
    sources = [NSMutableArray array];
    int const stops[] = {SIGTERM, SIGINT, SIGHUP};
    for (size_t index = 0; index < sizeof stops / sizeof stops[0]; index++) {
        // A handler, not SIG_IGN, which the server and all it starts would inherit. One ignored already (nohup) stays so.
        if (signal(stops[index], RowBotNoticeSignal) == SIG_IGN) {
            signal(stops[index], SIG_IGN);
            continue;
        }
        dispatch_source_t source = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, (uintptr_t)stops[index], 0, queue);
        dispatch_source_set_event_handler(source, ^{
            @synchronized (host) {
                if (!host.quitting && host.pythonTask.running) {
                    [host.pythonTask terminate];
                }
                host.quitting = YES;
            }
        });
        dispatch_resume(source);
        [sources addObject:source];
    }

    int code = 0;
    NSInteger quickRelaunches = 0;
    NSInteger errorRelaunches = 0;
    for (;;) {
        NSDate *started = [NSDate date];
        @synchronized (host) {
            if (host.quitting) {
                return code == RowBotRelaunchExitCode ? 0 : code;
            }
            [host prepareLaunch];
            host.pythonTask = [host startPythonLauncherWithArguments:arguments];
        }
        NSTask *task = host.pythonTask;
        if (!task) {
            fprintf(stderr, "row-bot: couldn't start %s\n", [host pythonIn:host.versionDir].fileSystemRepresentation);
            return 1;
        }
        [task waitUntilExit];
        code = task.terminationReason == NSTaskTerminationReasonUncaughtSignal ? 128 + task.terminationStatus
                                                                               : task.terminationStatus;
        RowBotLog(host.dataDir, @"serve_exited version=%@ pid=%d code=%d", host.activeVersion, task.processIdentifier, code);
        if (host.quitting || ![host relaunchAfterExit:host.activeVersion code:code]) {
            return code;
        }
        if (code == RowBotRelaunchExitCode) {
            errorRelaunches = 0;
            quickRelaunches = -[started timeIntervalSinceNow] < RowBotQuickRelaunch ? quickRelaunches + 1 : 0;
            if (quickRelaunches >= RowBotMaxQuickRelaunches) {
                fprintf(stderr, "row-bot: relaunch asked for %ld times within seconds; stopping\n", (long)quickRelaunches);
                return 1;
            }
        } else if (++errorRelaunches >= RowBotMaxErrorRelaunches) {
            fprintf(stderr, "row-bot: stopped after %ld failed starts in a row\n", (long)errorRelaunches);
            return code;
        }
    }
}

static int RowBotSelfTest(void) {
    RowBotHost *host = [[RowBotHost alloc] init];
    NSFileManager *fm = [NSFileManager defaultManager];
    BOOL ok = YES;
    NSMutableArray<NSString *> *failures = [NSMutableArray array];

    if (![[[NSBundle mainBundle] bundleIdentifier] isEqualToString:RowBotBundleIdentifier]) {
        ok = NO;
        [failures addObject:@"bundle identifier mismatch"];
    }
    if (![fm isExecutableFileAtPath:[host pythonIn:host.seedDir]]) {
        ok = NO;
        [failures addObject:@"bundled python missing"];
    }
    if (![fm fileExistsAtPath:[host.seedDir stringByAppendingPathComponent:@"app/launcher.py"]]) {
        ok = NO;
        [failures addObject:@"launcher.py missing"];
    }
    if ([host.seedVersion isEqualToString:@"0"]) {
        ok = NO;
        [failures addObject:@"bundle version missing"];
    }

    if (ok) {
        printf("row-bot-host-self-test ok bundle=%s seed=%s python=%s root=%s\n",
               [[[NSBundle mainBundle] bundlePath] UTF8String],
               [host.seedVersion UTF8String],
               [[host pythonIn:host.seedDir] UTF8String],
               [RowBotInstallRoot() UTF8String]);
        return 0;
    }

    fprintf(stderr, "row-bot-host-self-test failed: %s\n", [[failures componentsJoinedByString:@"; "] UTF8String]);
    return 1;
}

// --run-python HOME: whether HOME is a Row-Bot Python, the bundle's or a staged version's.
static BOOL RowBotIsRowBotPython(NSString *home) {
    NSString *real = [home stringByResolvingSymlinksInPath];
    NSString *seed = [[[[NSBundle mainBundle] resourcePath] stringByAppendingPathComponent:@"python"]
                      stringByResolvingSymlinksInPath];
    if ([real isEqualToString:seed]) {
        return YES;
    }
    NSString *versions = [[RowBotInstallRoot() stringByAppendingPathComponent:@"versions"] stringByResolvingSymlinksInPath];
    NSString *version = [real stringByDeletingLastPathComponent];
    return [[real lastPathComponent] isEqualToString:@"python"] &&
           [[version stringByDeletingLastPathComponent] isEqualToString:versions] &&
           RowBotIsVersionName([version lastPathComponent]);
}

// row-bot --run-python HOME [python arguments]: runs that Python inside this
// program, so a process that opens windows (the app window, the splash) is
// Row-Bot to macOS: the Dock, Cmd-Tab and Force Quit show Row-Bot and its icon
// rather than the bundled interpreter (B385). sys.executable stays HOME's python3.
static int RowBotRunPython(int argc, const char *argv[]) {
    if (argc < 3) {
        fprintf(stderr, "usage: row-bot --run-python HOME [arguments]\n");
        return 2;
    }
    NSString *home = [[NSString stringWithUTF8String:argv[2]] stringByStandardizingPath];
    if (!RowBotIsRowBotPython(home)) {
        fprintf(stderr, "row-bot: %s is not Row-Bot's Python\n", argv[2]);
        return 2;
    }
    NSString *pattern = [home stringByAppendingPathComponent:@"lib/libpython3.*.dylib"];
    glob_t found;
    if (glob(pattern.fileSystemRepresentation, 0, NULL, &found) != 0 || found.gl_pathc == 0) {
        fprintf(stderr, "row-bot: no libpython in %s\n", home.fileSystemRepresentation);
        return 2;
    }
    void *library = dlopen(found.gl_pathv[0], RTLD_NOW | RTLD_GLOBAL);
    globfree(&found);
    int (*bytesMain)(int, char **) = library ? (int (*)(int, char **))dlsym(library, "Py_BytesMain") : NULL;
    if (!bytesMain) {
        fprintf(stderr, "row-bot: could not load Python: %s\n", dlerror());
        return 2;
    }
    setenv("PYTHONHOME", home.fileSystemRepresentation, 1);
    setenv("PYTHONEXECUTABLE", [home stringByAppendingPathComponent:@"bin/python3"].fileSystemRepresentation, 1);
    char **arguments = calloc((size_t)argc - 1, sizeof(char *));
    if (!arguments) {
        return 2;
    }
    arguments[0] = (char *)argv[0];
    for (int index = 3; index < argc; index++) {
        arguments[index - 2] = (char *)argv[index];
    }
    return bytesMain(argc - 2, arguments);
}

// row-bot --move-plan BUNDLE ORIGINAL HOME: what the host does about Applications
// for an app running at BUNDLE that the person put at ORIGINAL.
static int RowBotMovePlanCommand(int argc, const char *argv[]) {
    if (argc != 5) {
        fprintf(stderr, "usage: row-bot --move-plan BUNDLE ORIGINAL HOME\n");
        return 2;
    }
    NSString *bundle = [NSString stringWithUTF8String:argv[2]];
    NSNumber *readOnly = nil;
    [[NSURL fileURLWithPath:bundle] getResourceValue:&readOnly forKey:NSURLVolumeIsReadOnlyKey error:nil];
    RowBotMovePlan plan = RowBotPlanMove(bundle, [NSString stringWithUTF8String:argv[3]],
                                         [NSString stringWithUTF8String:argv[4]], readOnly.boolValue);
    printf("%s\n", [RowBotMovePlanName(plan) UTF8String]);
    return 0;
}

// row-bot --install-copy SOURCE FOLDER VERSION: the copy behind "Move to
// Applications", into FOLDER/Row-Bot.app. It trashes nothing: it prints the
// app it replaced, which the host would trash.
static int RowBotInstallCopyCommand(int argc, const char *argv[]) {
    if (argc != 5) {
        fprintf(stderr, "usage: row-bot --install-copy SOURCE FOLDER VERSION\n");
        return 2;
    }
    NSString *displaced = nil;
    NSString *problem = nil;
    RowBotHost *host = [[RowBotHost alloc] init];
    if (![host closeRowBotAt:[@(argv[3]) stringByAppendingPathComponent:@"Row-Bot.app"]]) {
        fprintf(stderr, "row-bot: Row-Bot is still open. Quit it, then try again. Nothing was changed.\n");
        return 1;
    }
    NSString *installed = RowBotInstallCopy([NSString stringWithUTF8String:argv[2]], [NSString stringWithUTF8String:argv[3]],
                                            [NSString stringWithUTF8String:argv[4]], &displaced, &problem);
    if (!installed) {
        fprintf(stderr, "row-bot: %s\n", [problem UTF8String]);
        return 1;
    }
    printf("installed=%s\ndisplaced=%s\n", installed.fileSystemRepresentation,
           displaced ? displaced.fileSystemRepresentation : "");
    return 0;
}

int main(int argc, const char * argv[]) {
    @autoreleasepool {
        if (argc > 1 && strcmp(argv[1], "--run-python") == 0) {
            return RowBotRunPython(argc, argv);
        }
        if (argc > 1 && strcmp(argv[1], "--move-plan") == 0) {
            return RowBotMovePlanCommand(argc, argv);
        }
        if (argc > 1 && strcmp(argv[1], "--install-copy") == 0) {
            return RowBotInstallCopyCommand(argc, argv);
        }
        if (argc > 1 && strcmp(argv[1], "--quit") == 0) {
            return RowBotQuitCommand();
        }
        if (argc > 1 && strcmp(argv[1], "--version") == 0) {
            return RowBotVersionCommand();
        }
        if (argc > 1 && strcmp(argv[1], "serve") == 0) {
            return RowBotServeCommand(argc, argv);
        }
        if (argc > 1 && RowBotIsOneOf(argv[1], RowBotLauncherCommands)) {
            return RowBotLauncherCommand(argc, argv);
        }
        if (argc > 1 && RowBotIsOneOf(argv[1], RowBotNotOnMac)) {
            fprintf(stderr, "row-bot: %s isn't available in the Mac app\n", argv[1]);
            return 1;
        }
        for (int index = 1; index < argc; index++) {
            if (strcmp(argv[index], "--") == 0) {
                break;
            }
            if (strcmp(argv[index], "--self-test") == 0) {
                return RowBotSelfTest();
            }
        }

        NSApplication *app = [NSApplication sharedApplication];
        RowBotHost *delegate = [[RowBotHost alloc] init];
        app.delegate = delegate;
        [app run];
    }
    return 0;
}
