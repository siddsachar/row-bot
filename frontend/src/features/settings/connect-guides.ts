/**
 * Numbered connect steps for the built-in channels (Phase 15, parity rows
 * 42 and 45): what to do where, with the link, and which saved field the
 * step fills. Start, the test message and WhatsApp's code are steps the
 * sheet adds itself. Plugin channels show their own setup notes instead.
 */
export type GuideStep = {
  text: string;
  link?: { href: string; label: string };
  /** The channel field this step fills (its key). */
  field?: string;
  /** Slack's step that creates the app from Row-Bot's manifest (S1). */
  slackApp?: true;
  /** The field whose saved value Row-Bot builds this step's link from (Discord's invite, S2). */
  linkFrom?: string;
  /**
   * The fields whose saved values make the service offer this step's field
   * to pick from (SMS1: the SID and token list the Twilio account's numbers),
   * and the button that saves them.
   */
  choicesFrom?: { fields: string[]; label: string };
  /**
   * This step's field says who the person is, and pairing is folded under it
   * as the other way (SMS: their own number, or a code texted from their
   * phone), instead of being a step of its own.
   */
  pairInstead?: { summary: string; text: string };
};

/** The bot scopes Slack's runtime needs, and the two that let it follow a thread without a mention. */
export const SLACK_SCOPES = [
  'app_mentions:read',
  'chat:write',
  'im:history',
  'im:read',
  'files:read',
  'files:write',
  'reactions:write',
  'users:read',
];
const SLACK_THREAD_SCOPES = ['channels:history', 'groups:history'];

/**
 * Row-Bot's Slack app manifest (S1): Socket Mode (no public address), the
 * direct-message tab, mentions, interactivity for approval buttons, and
 * with `threads` the scopes and events to follow a thread without a mention.
 */
export function slackManifest(threads: boolean) {
  return {
    display_information: {
      name: 'Row-Bot',
      description: 'Your Row-Bot assistant in Slack.',
    },
    features: {
      app_home: {
        home_tab_enabled: false,
        messages_tab_enabled: true,
        messages_tab_read_only_enabled: false,
      },
      bot_user: { display_name: 'Row-Bot', always_online: true },
    },
    oauth_config: {
      scopes: {
        bot: [...SLACK_SCOPES, ...(threads ? SLACK_THREAD_SCOPES : [])],
      },
    },
    settings: {
      event_subscriptions: {
        bot_events: [
          'app_mention',
          'message.im',
          ...(threads ? ['message.channels', 'message.groups'] : []),
        ],
      },
      interactivity: { is_enabled: true },
      org_deploy_enabled: false,
      socket_mode_enabled: true,
      token_rotation_enabled: false,
    },
  };
}

/** Slack's "create an app from this manifest" page. */
export const slackAppLink = (threads: boolean) =>
  `https://api.slack.com/apps?new_app=1&manifest_json=${encodeURIComponent(
    JSON.stringify(slackManifest(threads)),
  )}`;

export const CHANNEL_GUIDES: Record<string, GuideStep[]> = {
  telegram: [
    {
      text: 'In Telegram, message @BotFather and send /newbot to make your bot.',
      link: { href: 'https://t.me/BotFather', label: 'Open @BotFather' },
    },
    {
      text: 'Paste the bot token it gives you. Row-Bot checks it with Telegram.',
      field: 'bot_token',
    },
  ],
  slack: [
    {
      text: 'Create the Slack app from Row-Bot’s manifest: pick your workspace, check what it asks for and choose Create.',
      slackApp: true,
    },
    {
      text: 'Choose Install to Workspace and Allow, then paste the Bot User OAuth Token (xoxb-…) from OAuth & Permissions. Row-Bot checks it with Slack.',
      field: 'bot_token',
    },
    {
      text: 'Under Basic Information › App-Level Tokens, choose Generate Token and Scopes, add connections:write, then paste the token (xapp-…).',
      field: 'app_token',
    },
    {
      text: 'Optional: paste your Slack member ID so Row-Bot knows it is you.',
      field: 'user_id',
    },
  ],
  discord: [
    {
      text: 'Create an application in the Discord developer portal and name it.',
      link: {
        href: 'https://discord.com/developers/applications',
        label: 'Open the developer portal',
      },
    },
    {
      text: 'On its Bot page, turn on Message Content Intent and save. Then choose Reset Token and paste the token here.',
      field: 'bot_token',
    },
    {
      text: 'Invite the bot to your server. Row-Bot builds the link from the token, with every permission it uses.',
      linkFrom: 'bot_token',
    },
    {
      text: 'Optional: paste your Discord user ID so Row-Bot knows it is you.',
      field: 'user_id',
    },
  ],
  sms: [
    {
      text: 'Sign in to Twilio and copy the Account SID.',
      link: { href: 'https://console.twilio.com/', label: 'Open Twilio' },
      field: 'account_sid',
    },
    { text: 'Paste the auth token.', field: 'auth_token' },
    {
      text: 'Choose the Twilio number Row-Bot answers on. Once the SID and token are saved, Row-Bot lists your account’s numbers.',
      field: 'phone_number',
      choicesFrom: {
        fields: ['account_sid', 'auth_token'],
        label: 'Find my Twilio numbers',
      },
    },
    {
      text: 'Paste your own phone number so Row-Bot answers you.',
      field: 'user_phone',
      pairInstead: {
        summary: 'Or pair from your phone instead',
        text: 'Get a code and text it to your Twilio number from your phone.',
      },
    },
  ],
  whatsapp: [
    {
      text: 'Optional: paste your phone number (+15551234567) so Row-Bot answers you without pairing.',
      field: 'user_phone',
    },
  ],
};

/** What starting a channel does, per channel, in one sentence. */
/**
 * A channel whose way in is pairing (EC-T1): the pairing step's own words, and the field for someone who already
 * knows their ID, folded under it instead of being a step of its own.
 */
export const PAIRING_STEPS: Record<
  string,
  { text: string; known: { field: string; summary: string } }
> = {
  telegram: {
    text: 'Get a pairing code and send it to your bot in a private chat, so it answers only you.',
    known: { field: 'user_id', summary: 'I already know my Telegram user ID' },
  },
};

export const START_NOTES: Record<string, string> = {
  sms: 'Connect SMS. Twilio needs a public address, so Row-Bot opens your tunnel and points your number at it.',
  whatsapp:
    'Connect WhatsApp. The first time installs its bridge (about 30 seconds), then shows a code to scan.',
};

/** Where Google, X, GitHub and Microsoft are set up (parity row 45). */
export const ACCOUNT_LINKS = {
  githubToken: 'https://github.com/settings/personal-access-tokens/new',
  githubCli: 'https://cli.github.com/',
  // Google's Quick setup for personal use (Personal mode): one page makes the
  // project and the client, for the person's own account only, with no
  // verification (checked 2026-12-16). Desktop app here; Web application to
  // sign in from another device through Row-Bot's public address.
  googlePersonalDesktop:
    'https://console.cloud.google.com/auth/overview/personal?apis=ws,wsmcp,tasksmcp&clientType=desktop&isAgent=true',
  googlePersonalWeb:
    'https://console.cloud.google.com/auth/overview/personal?apis=ws,wsmcp,tasksmcp&clientType=web&isAgent=true',
  xPortal: 'https://developer.x.com/en/portal/dashboard',
  // Microsoft Entra's app registrations, where Outlook's own app is made (checked 2026-10-22).
  microsoftRegistrations:
    'https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade',
};

/** The Microsoft Graph delegated permissions Outlook's own app asks for. */
export const OUTLOOK_PERMISSIONS =
  'User.Read Mail.ReadWrite Mail.Send Calendars.ReadWrite offline_access';
