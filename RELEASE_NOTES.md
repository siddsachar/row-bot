# Row-Bot - Release Notes

---

## v5.6.0 - Projects

Row-Bot 5.6 adds projects: related chats share instructions, the settings new chats start with and memory, and one
chat can run a whole project. It also brings Keep going, Google Drive, Docs, Sheets and Tasks, Row-Bot watching
videos, many more apps, Row-Bot on a phone quicker and with a calmer look, and computer use on a newer Cua Driver. If
you update from 5.5.2, read **Before You Upgrade** at the end.

### Projects

- **Projects in the sidebar** - group related chats in **Projects**. Make one with **New project**, then start chats
  in it from its page, or move chats in with **Move to project…** in a chat's menu, by dragging, or several at once
  from the Library. On a phone, projects are chips above the chats.
- **Instructions for every chat** - a project's instructions reach every chat in it, and new chats start with its
  model, agent, approval level and code folder. Chats already in it keep their own settings.
- **Documents for a project** - add documents from Knowledge or upload new ones on the project's page. Its chats
  search only those, and **Always include** sends a short one in full with every message. **Upload** offers **Add and
  read**, so a new document is ready for its chats in one press.
- **Memory that stays with the project** - what Row-Bot learns from a project's chats and documents is recalled
  there, never in another project's chats. What it knows about you stays general memory, and chats outside projects recall
  everything as before. Knowledge filters memories by project, and **Move to general memory** shares one with every
  chat. To keep a chat out of memory, make it incognito, in a project or not.
- **Run a project from one chat** - **Run from one chat** makes a coordinator chat that plans the work and starts the
  other chats, with a board on the project's page showing each chat's state and time, which ones were stopped or
  didn't finish, and the tokens of a chat that keeps going.
- **Find and organise** - search a project's chats and messages from its page, filter the Library by project, give
  a workflow a project so its runs land there, and use `/project` in a chat app to show or change a conversation's
  project. Archive a project to set it aside; delete it with **Undo**, keeping its chats unless you choose otherwise.
- **Going back to 5.5.2 keeps everything** - if Row-Bot goes back to 5.5.2, every chat, memory, document and
  workflow is still there, but 5.5.2 doesn't show projects and recalls every memory in every chat, as 5.5 always
  did. Back on 5.6, each chat is in its project again and project memories stay with their project.

### Memory And Knowledge

- **See what Row-Bot remembers, as it happens** - when Row-Bot saves a memory in a chat, the chat shows
  **Remembered** with its name, **Edit** and **Undo**. A reply lists the memories it used; **Hold for review** stops
  one being recalled until you check it. Until then the model only hears that something is held when it searches your
  memories, never the memory's name or words. You still see it in Knowledge, and can ask for it to be changed or deleted
  by its name.
- **See what an update changed by itself** - when Row-Bot updates a memory and changes or leaves out something you
  said nothing about, the chat and the memory show it: "Changed: Lives in Leeds, now Lives in London" with **Put it
  back**, or "Left out: …" with **Keep it too**, each with **Undo**.
- **Dates that say when they are** - a birthday or renewal in For you says "in 3 days", counted to the day itself, also
  after **Not now**. **Open memory** opens that memory, not the whole list. A morning brief written in plain sentences
  shows its words.
- **Forget what a chat taught** - a chat's **⋯** menu has **Forget what Row-Bot learned from this chat…**. It counts
  the memories before you decide, and you can bring them back for 30 days or delete the copy sooner. A memory that also
  holds something from elsewhere, such as one you wrote yourself, stays, and the review names it. Some memories
  saved before 5.6 don't record their chat, and the review says how many. The chat itself, earlier backups and notes you
  wrote in your wiki vault stay.
- **Less is left of a deleted memory** - its words now go from Dream Cycle's history, the memory database, the
  Activity log, answered approvals, reminders and Learning's lessons too, also for memories you deleted before 5.6. A
  delete also finishes when memory search can't be updated at that moment, such as on a full disk. A chat that used the memory no longer hands it to the model again, though its messages stay as they are until you
  delete the chat. After a Forget, the words go once its 30-day Undo copy goes, or when you
  choose **Delete the copy now**, which takes it out of your wiki vault too and says first what stays there. The log no
  longer names memories, and the backups Row-Bot makes of your memory before a clean-up review or the first Dream
  Cycle go after 30 days (copies an earlier version made, 30 days after you update). Your own backups and the newest
  three copies set aside by a restore stay on purpose, and can still hold it.
- **Where a memory came from** - a memory names the chat, document or import that taught it, and the last five
  times Row-Bot used it.
- **A clearer Knowledge** - one header holds **Scope**, search and **+ Add**, above four views: **Memories** (graph
  or list), **Documents**, **Review** and **Activity**. Clean-up suggestions are in Review. Activity says in plain words what
  Dream Cycle did and what changed, with the exact record under **Details**.
- **Knowledge on a phone** - it is a row on Home, and shows your memories as a list or a graph. A memory opens in a
  sheet with its links, where it came from and its actions. Documents, Review, Activity and Scope work there too.
- **Export your memories** - Knowledge's menu has **Export memories**, on the computer and the phone: a .zip with one
  Markdown file per memory, the same memories as data for another app, and a list of anything left out. With a
  **Scope** chosen, it holds only that scope's memories. It is saved where you choose and sent nowhere.
- **Your preferences reach your plans** - when you ask Row-Bot to plan, find, book, order or buy something, or how to
  get somewhere, it now recalls the standing preferences you saved, such as "I only travel by train", even when they
  share no words with the request.
- **One settings page for memory and documents** - Settings › Memory & documents holds what the Memory and Documents
  pages did, and old links still work. Adding documents and seeing how your memories link are now in Knowledge.
- **Memory off means off** - with memory switched off in Settings › Memory & documents, Row-Bot saves no
  memories by itself and recalls none, and documents you add are only made searchable. What is saved stays, and what
  you say meanwhile isn't read for memories later. Asked in a chat to turn memory on again, Row-Bot always asks you
  first, also on Hands-off; restoring a backup and **Start from defaults** say so when they turn it on.
- **No false warning under the Markdown copy** - Settings › Memory & documents no longer asks you to choose the folder
  again each time you open it. On this computer it says whether edits of yours wait to be synced, and the number of
  articles counts those Row-Bot wrote, without its own lists or notes of yours in the same folder.
- **A moved vault folder is never made again empty** - with the folder missing, saving a memory made a new empty one
  under the old name, and the warning went away. Row-Bot now writes nothing there, keeps the warning, and writes
  what waited once the folder is back or you choose where it is now.
- **Settings save while Row-Bot works** - a switch pressed after a document had been read or a memory saved in the
  background was refused with "Settings changed after you opened them". Only a setting someone changed says that now.
- **A document's page after you correct it** - **Edit summary** is one text box, and the page shows the new text at
  once. **Read saved documents** goes away once they are read, and the count leaves out removed and skipped ones.
- **What you write in the Markdown copy stays** - after **Sync vault edits**, the next export could replace text you
  had written in an article. Your text now stays. An article with an edit Row-Bot can't save is left exactly as you
  wrote it, not synced, and the sync says why.
- **A lost quote no longer renames a memory** - in the Markdown copy, a `subject` line without its closing quote gave the
  memory a wrong name at the next sync. Row-Bot now leaves an article whose top lines it can't read as it is, and says
  so under the sync result.
- **Exports that never replace your files** - exporting a conversation to your Markdown copy never replaces another
  file of the same name, and saving a finished video into the workspace asks first on **Ask**.
- **Rebuild the wiki vault in Settings** - asked to rebuild your wiki vault, Row-Bot now points you to **Rebuild vault
  files** in Settings › Memory & documents, which keeps files you wrote or edited, instead of rebuilding it during a
  chat, where it couldn't be stopped. Asked how many articles you have, it still answers. A wiki vault search puts the
  article with that name first.
- **The search model is in Settings › Models** - it finds your memories and your documents, so it moved there from
  Settings › Documents. When search isn't working, Row-Bot says the cause and links to the setting that fixes it.
  While the search model is busy, a new memory waits to be added to search and is still found by its words.
- **An earlier version says more** - where an earlier version replaced what a memory said with one new fact, Knowledge
  shows what the older copy on this computer still has, and you pick what to add back.

### Documents

- **Answers from a whole document** - ask Row-Bot to list every deadline in a contract, and it reads all of it for your
  question, one section after another, and shows which one it's on. **Stop** keeps what it has found, so the same
  question carries on from there. If the model isn't on this computer, Row-Bot asks first, once for each chat, document
  and model. Ask what a document covers, and it answers from the summary and sections it already has.
- **Find the exact words, and check them** - document search also finds exact words, such as a name, a clause or an
  invoice number. Answers link to where they come from, such as **Lease.pdf, p. 3**, and the link opens the document's
  page at those words. A small model sometimes leaves the link out.
- **A page for each document** - in Knowledge › Documents, a document's name opens its page: which model read it and
  where, its **Summary** with **Edit summary**, its sections and **Facts found**, and **Ask about this**, **Retry**
  and **Remove**.
- **Point a chat at documents** - choose documents for a chat with **+ › Add resource… › Document** (on a phone, **+ ›
  Ask about a document**), with `@` and part of a name, or with **Ask about this** on a document's page. They show as
  chips above the message box, and the chat searches only those, up to 20.
- **Keep a chat's file in Knowledge** - a file in a chat or in Library › Media has **Keep in Knowledge**. Choose
  **Read all** or **Only make it searchable**, after Row-Bot says which model reads it, where, and who gets its text.
- **Word and EPUB files** - attach a Word document (.docx) or an EPUB book to a chat and Row-Bot reads it, and adding
  them to Documents now works. A long file's tile says how much Row-Bot sees at first, such as "Sees 1–15 of 310
  pages".
- **Documents are searchable several times sooner** - on most computers, Macs included, Row-Bot's own search model
  (Mixedbread or Qwen3) now gets through your documents and memories several times faster. Nothing is indexed again.
- **Documents take half the space** - Row-Bot no longer keeps a second copy of each document it has finished reading.
  Copies left by earlier versions show in Settings › Storage › **Document copies**: **Set aside** keeps them 30 days
  with **Put back**, then deletes them. The second name Row-Bot gave each document's file while finishing it goes too.
- **Removing a document keeps what you added** - the memories learned only from it are deleted for good, and the
  question names them. One that you, a chat or another document added to stays, and so does one from before 5.6 that was
  changed since. **Show** lists what stayed. Row-Bot also no longer joins a memory you wrote with one from a document:
  in 5.5.2, removing that document could delete yours too.
- **Removed documents are really gone after 30 days** - when you remove a document, Row-Bot deletes every copy it made
  of the file 30 days later, and the copy in your wiki vault unless you edited it. **This also covers documents you removed before
  this update**: earlier versions kept those copies for good, and now their 30 days start when you update. A damaged
  list of your documents that Row-Bot set aside goes the same way, and so does an earlier search index, unless it has
  the last text of a document you didn't remove. That one stays until you delete it in Settings › Storage, and until
  then it can also have text of documents you did remove. Rebuilding the document index brings back the documents it
  can; once they are all back, the old index goes after 30 days too. To keep a file, copy it somewhere else within
  those 30 days; to delete copies sooner, use Settings › Storage.
- **A restart no longer leaves a document hanging** - reading that Row-Bot's closing interrupted says so at once, with
  **Start reading** to go on, and documents added after a start no longer wait a minute and a half. A waiting upload
  says what it waits for.
- **Your yes is for a document and its model** - when reading a document would send it to a model that isn't on this
  computer, Row-Bot names who gets it and waits, whether you press **Retry** or **Resume**, choose another model, also
  while a document is being read, or update while documents wait. The document says **Waits for you**, and so does Home.
  What you agreed to isn't asked again, and models on this computer never ask. A document already read in full is
  finished without asking while search runs on this computer, and **Resume all** says how many uploads go on and how
  many wait for you. With no model chosen, the document says that reading needs one.
- **Retry always answers** - pressed while the page was still loading, **Retry** on a document could do nothing. It now
  runs as soon as it can, and the document says so when it can't. A document's own page follows its reading to the end.
- **An edited article holds no document up** - when an article you changed in your wiki vault waits for you, new
  documents are finished all the same.
- **No second copies left behind** - with the wiki vault on, documents that were only made searchable kept their
  working copy. It now goes like the others.
- **Removed documents stay out of search** - with the wiki vault on, rebuilding the document index could bring back
  documents you had removed, or keep one you removed afterwards. If you use the wiki vault and rebuilt the document
  index before 5.6, rebuild it once more: documents you removed since then leave search.

### Approvals

- **Your answer decides the card** - an approval card is decided by what you answer, also when you change the chat's
  approval level while it waits. The new level counts for what comes after, and Block lets nothing through.
- **Change the approval level while Row-Bot works** - it counts from Row-Bot's next action. Work Row-Bot does by itself,
  like a workflow or a helper agent, only gets stricter. A stricter level from `/approval` in a chat app counts from the
  next action too. Activity shows each change. Settings that must wait until Row-Bot is done now say so when you tap
  them, on the phone and on the computer.
- **An agent's own approval level now counts in chats too** - an agent set to Ask asks, also in a chat on Auto or
  Hands-off. The chat shows the level Row-Bot really works on. Your own choice for the chat counts again once you choose
  another agent.
- **Downloads ask in plain words** - when Row-Bot needs to download something once, its card says what for and how big,
  such as "To transcribe this, Row-Bot needs a one-time 486 MB speech download.", with **Download** and **Not now**.
  Where it comes from and its licence are still on the card. Cards in chat apps keep Approve and Deny.
- **You approve only what you can read** - in a chat, on your phone's Home and in Buddy's window, **Approve** is there
  while the card shows the whole request: what will run, in which folder, and why the reviewer asked you. When some of
  it doesn't fit, **Review** stands in its place and opens all of it, with **Approve** at the end; Ctrl+Enter opens
  Review too. **Deny** is always there. While Row-Bot uses your computer, Buddy's bar grows to show the whole request
  with **Approve** and **Deny**, clear of what it asks about, and goes back once you answer; one that needs more than a
  third of the screen is approved in Row-Bot.
- **Allow in this chat says exactly what it covers** - on a command's card, the line under it now says which later
  commands your yes covers in the chat's folder. Running programs and changing files that are there count apart, and a
  command that deletes or goes outside the folder asks each time. **Always allow** reads a command the same way,
  and your list of rules says when a command asks now.
- **See what changes in a code folder** - the card to apply container changes lists each file and shows the change
  itself, and Row-Bot asks again if a file changed before you answered. Cards for commits, pushes, merges and pull
  requests list what goes in them. Ask and Auto now say that Row-Bot edits files in a code folder without asking.
- **Buddy's bar leaves the keyboard alone** - on Windows, Buddy's bar and marks no longer take the keyboard from the
  app you or Row-Bot are using when they open.
- **See all of what gets sent** - when Row-Bot is about to send from an app on your computer, its approval shows
  everyone it goes to, in To, Cc and Bcc, and the whole message. When there are more people than it can read, it says
  so. Before, it named only who was in To and stopped after 160 characters. A very long message says that it was cut,
  and how long it is. A command for a terminal and the names of files to upload show whole too, and Row-Bot types exactly
  what you approved: a text too long to type at once is refused, never cut. What Row-Bot couldn't read or had to cut
  can't be approved from a chat app, and neither can a click in a window whose controls it can't read.
- **Chat apps show the whole request too** - in Telegram, Slack, Discord, WhatsApp and SMS, a long request comes in
  several messages, with **Approve** only under the last one. One that is too long (more than 3 SMS, or 8 messages
  elsewhere) or didn't all get through has only **Deny**, and says what to do.
- **Each answer goes to its own request** - in Telegram, Slack and Discord, the buttons on an earlier request no longer
  answer a newer one. Where a plain "yes" could mean another request, Row-Bot asks for a short code, like YES 47. A
  plain "no" denies whatever waits in that chat.
- **Row-Bot's own actions ask as themselves** - when Row-Bot asks to run the Dream Cycle now, open the log folder or
  restart a chat app, the card asks it plainly ("Restart Telegram?") with a button named for it, such as **Run** or
  **Restart**. When it asks to make a chat stricter, the card shows the level now and after, such as Auto → Ask.
- **Payments from an app's view always ask** - when an app's view in a chat calls a tool that moves money, Row-Bot
  asks you at Ask, Auto and Hands-off, an app's Full access included, and Block refuses it. Only you can answer, in
  Row-Bot itself, not from a chat app.
- **Changing a file in the workspace asks at Ask** - at Ask, Row-Bot asks before it saves, replaces, edits, adds to or
  copies over a file in the workspace, and Block refuses it. On Auto, new files are saved and the reviewer looks at
  changes to files that are there; Hands-off runs them. A code folder is different: Ask and Auto still let Row-Bot
  edit files there without asking.
- **See what changes in a file before you approve** - the card for saving, replacing, editing or adding to a file has
  **Review**, which shows the change: the lines that go and the lines that come, also on the phone and for a sandbox's
  card. A long change shows its first lines, and **Approve** comes once **Show all of it** has opened the rest. A
  picture, a PDF, a copied file or a very large file gives its size instead. If the file changed before you answered,
  Row-Bot asks again with the new change. The text is kept only while the card waits. A chat app gets the change with
  the request, as it gets a command, or has only **Deny** when it can't show all of it.
- **Moving never replaces a file** - when a file is already at the new place, Row-Bot moves nothing and says so.
  The card for creating a Custom Tool names the settings file it saves in the tool's folder, and says when it replaces
  one.
- **Read-only commands outside the workspace ask** - at Ask, a command that only reads, such as listing a folder, runs
  at once inside the workspace and asks when it reaches outside it, such as the folder above or your home folder. On
  Auto the reviewer decides, Hands-off runs it and Block refuses it.
- **A folder is deleted on one card** - asked to delete a folder in the workspace, Row-Bot asks once, naming it and
  counting what is in it, such as "Delete folder drafts and the 12 items in it?", and deletes it with everything in
  it. On Hands-off it goes without a card, as a file does. A folder with things in it outside the workspace isn't
  deleted whole.
- **Row-Bot never deletes your workspace, code folders or home folder** - a command or file tool that would delete,
  empty or move away the workspace, a code folder, your home folder or a folder that holds one of them is refused
  before any card, at every approval level, Hands-off included. That goes for every chat, a code folder's own too,
  where `git clean -fdx` still works as ordinary work and asks by your approval level.
- **Row-Bot asks before a helper works in a folder you haven't added** - the card names the whole folder, and your yes
  adds it to your code folders. It also asks before a helper or a new chat gets its own Git copy of your repository, and
  says where the copy goes; both are one card. Block refuses them. A helper is never given your home folder, a whole
  drive, a system folder or Row-Bot's own data.
- **Undoing a change asks** - when Row-Bot undoes one of its changes in a code folder, the card shows each file first,
  and says when it is a change you saved yourself. **Undo** in the Developer panel works as before.
- **A no to a sandbox holds for a workflow** - when a workflow's run asks to use one of your sandboxes and you say no,
  its later runs don't ask again. If you write in its chat and your own message needs the sandbox, Row-Bot asks you
  then. A no to one request inside the sandbox is asked again on the next run.
- **Each answer has its own line in Activity** - when one step asked you two things, Settings › System › Activity kept
  one line for both, and could say **Not answered** after you had said no. Now each question keeps its own answer.
- **A refused change says so in the chat** - when Block kept Row-Bot from changing a file in a code folder, the chat still
  showed a green tick and "Wrote a file". What was refused now says so without opening it, and why, such as "Didn't
  write a file · this chat is on Block" or "Didn't delete a file · you said no". That goes for files, commands, Git and
  apps alike.

### Chats, Tools And Answers

- **Chats share a code folder without standing still** - a chat takes its code folder when it first uses it, not when
  its turn starts, so chats that don't touch the code work side by side. One that has to wait says **Waiting for the
  code folder**, with **Stop**, and a project's board shows it too.
- **Keep going until it's done** - press **∞** beside Send, or type `/keepgoing` and what to do, and Row-Bot keeps
  working until it's done. One row above the message box shows how long it has run, its tokens and what it costs, with
  **Stop**. What you asked shows as your message, with its files. In a chat with a code folder it offers a
  check, such as **Check with `npm test`**, and asks before it runs it. This replaces goal mode: see **Before You Upgrade**.
- **Larger jobs are checked before the answer** - when Row-Bot finishes a longer piece of work, it goes back once to
  what you asked and looks at the result before it answers. Meanwhile the chat shows **Checking it against your
  request**: open it to read the answer so far. It takes some more time and tokens, and how much it helps isn't
  measured yet. Small jobs and questions are answered at once, as before; an app that already sent or changed
  something in the job, also through a helper agent, isn't run again by the check, and the check starts no helpers;
  what it runs asks by your approval level like anything else. Turn it off in Settings › Preferences › Check larger
  jobs before answering.
- **Local models say why you're waiting** - before a model on this computer gives its first word, the chat says
  **Loading the model…** or **Reading your message…** instead of Waiting for the model….
- **Row-Bot links to your other chats** - ask it to find a chat, and its answer has a link that opens it, under the
  chat's current name. In chat apps, emails and exports, the name stands there instead.
- **YouTube links read as their transcript** - with the YouTube app on, a YouTube link you share is read as the
  video's transcript, not the page around it.
- **See a drawn reply's JSON** - a reply that draws an interface has **Show the JSON** next to Copy, and **Show the
  drawing** brings the drawing back. Ask for the JSON or code behind something Row-Bot drew, and it shows it as code
  instead of drawing it again.
- **Markdown files read like a reply** - a Markdown file opened in Row-Bot's viewer is shown formatted, with **Show as
  text** for its source.
- **Containers, not sandboxes, for code folders** - a code folder's Docker mode is now called a container everywhere:
  its settings are under **Where commands run**, with **Container network**, **Container image**, **Prepare
  container** and **Rebuild container**. "Sandbox" now means only Row-Bot's own Sandbox.
  A container goes on running after you quit Row-Bot, until you choose **Clean up container**. It works on its own copy
  of the folder: after you edit files yourself, choose **Rebuild container** to take your edits over.
- **Throw away a container's changes** - changes you had refused waited for ever, and Save, Rebuild and Clean up stayed
  greyed out with no reason. **Container changes** now has **Throw away** beside **Import selected changes**, and the
  settings say why they're greyed out. Your code folder isn't touched. It also works for changes too large to import,
  and those no longer stop the **Git** tab from working.
- **Sandbox outboxes say what they are** - in a sandbox, a workflow's messages go to the **Telegram outbox** or
  **Email outbox**, and each line on a run says **Saved here, not sent**. Sandbox workflows saved before move over by
  themselves. A new Sandbox you don't name gets its own name: Sandbox, Sandbox 2, and so on.
- **Back up from a chat** - ask Row-Bot to back up, and once you approve it with **Back up**, it makes the same backup
  as Settings › Data, in your workspace's Backups folder on this computer and nowhere else.
- **Delete a chat's file** - a file's **⋯** menu, in a chat's details and in Library › Media, has **Delete…**. It says
  what goes and how much space it frees, and **Undo** works for 10 minutes. A file still in use says what uses it.
  Row-Bot can delete one too when you ask, as the chat's approval level allows, with the same Undo.
- **File edits leave Git's own files alone** - Row-Bot's file edits don't change `.git`, in a code folder or anywhere
  else. Branches and commits go through Git, as before, and files like `.gitignore` and `.github` are edited as usual.
  In a code folder inside a bigger repository, a patch now lands in that folder.
- **More tools ask as the file tools do** - charts, pictures Row-Bot looks at, and folders read or repositories cloned
  for a custom tool now follow the chat's approval level when they use files outside the workspace or save new ones.
- **Watches say how often in words** - a watch's card, Home and its approval say "every day" or "every 2 hours"
  instead of "every 1440 min". On a phone, **Make this a workflow** shows what the workflow will do, with **Create
  workflow** and **Cancel**.
- **Workflows open when you press** - **New workflow** no longer jumps as the Workflows page loads, so an early press
  lands, and when the editor can't open it says so. A watch you made into a workflow is really put away, also if you
  reload right after saving.
- **Settings change the chat you're in** - Settings opened from an older chat could change the newest chat's settings,
  such as Buddy or approvals. They now act for the chat you have open.
- **Row-Bot stops repeating itself** - the guard against a reply calling the same tool with the same request again and
  again never took effect. Now the fourth identical call in a row is refused and the fifth ends the reply.
- **Search finds what you typed** - in the command palette, a word no longer matches its letters scattered across
  unrelated settings, misspellings still find their page, and a workflow or agent found by its description shows the
  matching words marked.
- **A new chat leaves you where you are** - over a slow connection, a new chat could move you to its message box after
  you had already pressed something else, which on a phone brought up the keyboard. It now goes there only if you haven't,
  and what you type from the press on is all in the box, also right after you open a chat from the list.
- **The approval level stays in sight** - in a narrow chat, such as beside an open design, the shield stays next to **+**.
- **A lost connection no longer holds up a new chat** - when the connection dropped just as you sent a message from Home or
  pressed **New chat**, no new chat would start until you reloaded the page. Now your message stays on Home and goes by
  itself once Row-Bot can be reached again, unless you change it, and **Try again** works too. After ten minutes nothing
  goes by itself any more: your message stays in the box for you to send. A message in a chat, a new design or code folder,
  a fork, a skill, a project and a workflow recover too, and nothing is made or sent twice.
  When the page closes or reloads right after you press Send, the message no longer also waits in the box once it arrived.
  If its chat was made but the message never got there, your next new chat opens that one, so no empty
  "New conversation" is left behind.
- **A press that found no connection says what happened** - a chat that couldn't be deleted says so and is back in the
  list, a name that couldn't be saved says why, and **Disconnected** beside **Approve**, **Deny** or **Stop** goes once
  Row-Bot can be reached again.
- **A lost connection no longer blocks a design's panel** - after a change, an export or sharing whose answer was lost,
  the panel refused every other one until you reloaded the page. Now Row-Bot finds out by itself how it went, and the
  next one goes through. A colour or style that never arrived is kept, and **Apply it again** sends it.
  The panel now says all this in plain words, in one message, without a change number.
- **A lost connection no longer throws away what you were writing** - when the connection dropped for a moment, or you had
  to sign in again, unsaved text in a file, a design, a workflow, Knowledge, Skills, Settings and other editors was gone.
  It now stays until you save or discard it. If you press save while Row-Bot can't be reached, a file or design editor
  says that nothing was saved and keeps your text. If the file or design changed meanwhile, you are asked first, as before.
  A typed key or password goes as soon as this device is signed out. After you sign in again, a change Row-Bot couldn't
  confirm is never made a second time by itself: the page says it may already be saved.
- **What you put in a field stays there** - on rare occasions, text pasted, dictated or typed at the very moment the page
  redrew itself, such as just after a chat opened, disappeared. It now stays, in every text field.
- **A draft stays in its own chat** - after a reload, opening **New chat** could move the unsent text of the chat you
  had open into the new one. That text now stays where you wrote it.
- **A steadier chat** - an answer is no longer drawn again from scratch as it finishes, so a video doesn't load twice
  and the chat doesn't jump. A chat that is opening no longer jumps down and back, a reply's first words no longer
  blink, and the docked Buddy shows a turn's progress as it happens.
- **Quit in the middle of a reply** - open Row-Bot again and the chat says "The response was interrupted", with
  **Resume** to go on from the words it had. Before, your question stood there with nothing under it.
- **Nothing is sent twice after a restart** - if Row-Bot closed while it was sending, ordering or changing something,
  that step now says it may have gone through or not. Whether you press **Resume**, try again or write on, Row-Bot looks
  first and asks you before it does it again. Before, **Resume** could do it a second time without a word.
- **A waiting message stays until you send it** - if Row-Bot stopped just as it was about to send a message you had
  waiting, or couldn't save it to the chat, the message locked or disappeared after a restart. It now stays above the
  message box until you send, edit or discard it. Thanks to @Dripping5384. (#2132)
- **Apps that come with a package work in chats** - such an app said "Ready", but no chat could find or use its tools
  while **Apps** was on.
- **A huge sum no longer freezes Row-Bot** - asked for something like the factorial of a billion, the calculator kept
  all of Row-Bot waiting, **Stop** included. It now says at once that the number is too big.
- **Tidier names, tables and charts** - a new chat's first name no longer shows Markdown marks such as `**`, a table's
  pinned first column has a visible edge, and an untitled chart with several series no longer heads itself with their
  names.
- **No chat called "</think>"** - some models put such a tag before the title they give a chat, and it became the
  chat's name. Row-Bot now takes the title after it, or keeps the first words of your message.
- **Mockups you can click through** - in the chat of a landing page, app mockup or storyboard, ask Row-Bot to add
  screens and link them. Exported as HTML, the links work, and a small **Screens** menu leads to screens no link
  reaches. A shared app mockup now fits a phone's window instead of being cut off at the left.
- **Design pages fill their frame** - slides and pages Row-Bot wrote no longer show scroll bars at their edges or sit
  8 px off in exports; a page that sets its own margin looks as before. An export whose pictures are all the design's
  own no longer warns that some couldn't be included offline.
- **Quick clicks no longer run into "too many requests"** - trying a video again and again, or changing screens fast,
  could have Row-Bot refuse one of the window's own reads. The window now waits its turn. What you type in Claude's
  sign-in also shows at once, and no longer holds up the rest of the window.
- **No false alarm as you leave a page in Safari** - when you left a page that was still opening, "This page couldn't
  load" could show until the next page came. It now shows only when the page really can't load, about 2 seconds later.
- **The Library says what a filter hides** - chats you ticked stay ticked when you choose another project or type, and
  Pin, Move, Export and Delete still act on them. The bar now says how many you can't see, such as "2 selected · 2
  hidden by the filter". On a phone, **Delete** no longer hangs over the edge of that bar when one chat is ticked.
- **Pin a chat and keep writing** - after you pinned, unpinned or moved the chat you had open, its next message was
  refused with "This changed somewhere else" until a reload. It now sends, also when another window changed the chat
  first.
- **Change a design by hand and keep writing** - right after you changed a design yourself, your next message could be
  refused with "This changed somewhere else", and Talk could refuse to start. A message now waits for your change to
  save and goes with it. One you wrote while Row-Bot was changing the design is no longer left paused either. If the
  design is gone, or the chat's approval level was changed elsewhere, the chat says your message wasn't sent and why.
- **Change a setting and send at once** - on a slow connection, a message sent while Row-Bot was answering, right after
  you picked another approval level, stayed in the box and the reason was gone before you could read it. A message now
  waits for the level, model, agent, mode, thinking level, folder or incognito you just changed, then goes once, with
  it. If the change isn't saved, the message stays in the box and the chat says why until you do something about it.
  An approval level that wasn't saved, after a lost connection for example, is always said now, and the button shows
  the level the chat is on.
- **A message sent just as an answer ends isn't lost** - pressing Enter or Send in the moment an answer ended could do
  nothing, and the message stayed in the box. It now goes by itself, once, with the files and model it had, and the box
  says so if it takes longer than a second. The same counts for something added to an answer as it ends, for Send in a
  chat that is still opening, and while the connection is gone for a moment. After half a minute, or when you press
  Stop, it stays in the box, which says that it wasn't sent.
- **A chat can be deleted while it works** - deleting a chat that was still answering, or waiting for its model, could
  leave it in the list for good, where it opened with "That conversation was deleted." Row-Bot now stops its work and
  its helpers first, then deletes it. **Undo** brings all of it back: what the answer had said so far, and the messages
  that waited, which stay unsent until you send them. If the work doesn't stop within ten seconds, nothing is deleted
  and Row-Bot says so; the same goes for a project deleted with its chats. A chat an earlier version left like that
  opens again after the update.
- **A waiting message says why it stopped** - when the code folder a waiting message was written for moved, now leads
  somewhere else or got other settings, the message says what each was and is now, and **Send now** sends it for the
  folder as it is. Before, it stayed refused until you discarded it.
- **New design and New code folder close when they're done** - the window no longer stays on top of the chat it opened,
  and the next one starts fresh.
- **A click in the sidebar opens the chat you clicked** - also when another chat moves above it at that moment.
- **Long chats take less memory and disk space** - Row-Bot kept earlier copies of a long chat in memory, and saved the
  whole chat once more for each tool it used in a step. Both are gone, and a step in a very long chat is quicker.

### Video And Pictures

- **Row-Bot watches videos** - ask about a moment or stretch of a video, in a chat, your workspace, a recording or an
  edit, and a model that sees images watches it as frames with their times, and hears what's said with the speech
  model on this computer. The speech model downloads only after you agree.
- **The finished-video check watches motion** - when Row-Bot makes or edits a video, its check also looks at a few
  short stretches with your vision model for stutter, freezes and words on screen too briefly to read. A jump is
  measured from the frames and named at its exact time, and the check says whether your own clip has it too.
- **No sound is a choice** - ask for a silent video, or turn on **No sound** beside the music in the Video panel. The
  video is made without any sound, its check takes that as wished, and its lines and music are kept for when you turn
  it off.
- **Titles and captions no longer cover each other** - in a tall, square or 4:5 video, a scene's title could sit under
  its caption, so neither could be read. The title now moves up to make room, and the check of a finished video says
  so if the two ever meet.
- **The live preview has your video's shape** - as you edit a tall or square video, you see it in that shape, with its
  title and caption where the video will have them. Beside a chat, a video edit that is 40% done now says 40%, not
  0.4%.
- **The Video panel holds still** - when a video arrived, or as you typed the first letter in a scene or a storyboard,
  what was below could move, and a press on **Make** could land beside it, mostly in Safari. The preview is now there
  from the start, and the panel stays in place. Turn your phone or resize the window while you type, and your place
  and cursor stay.
- **Unsaved changes to a video are kept** - closing the Video panel or reloading the page dropped them without a word.
  They now stay in the window until you save or discard them, and **Save** stays in sight however far you scroll. If
  Row-Bot makes a newer version meanwhile, you choose which to keep.
- **A video's card in the chat keeps up** - made or changed in the Video panel, a video's card in the chat still said
  **Storyboard** until you reloaded the page. It now follows the panel and plays the video once it's made. Pressing
  **Save** or **Discard** in the panel from the keyboard leaves you at the scene you were changing.
- **The Video panel says why where you pressed** - when **Make video** couldn't start, such as without ffmpeg, the reason
  stood at the very foot of the panel, out of sight. It now shows beside the button you pressed, for every button in
  the panel, until the next press.
- **The preview shows your pictures** - before a video was made, a scene from a picture or a workspace clip played as a
  black screen for 3 seconds. It now shows that picture, or the clip's first, for as long as the scene lasts.
- **Stop ends a picture or video being made** - Stop waited until the provider had finished, for up to minutes, with
  every provider except ChatGPT. It now ends the request, the wait for a video and its download at once, and the watching
  of a video too. A video the provider has already started may still be finished, and charged, there.
- **Stop counts on the first press** - pressed just after the chat had changed, such as its name or approval level, Stop
  could be refused with "This changed somewhere else", and the answer went on until you pressed again. It now always
  stops it, and so does **Stop** on a helper.
- **Stop ends a command in a container** - with a code folder in a container, the command went on in there after Stop,
  and the chat waited until it had ended by itself. Stop now ends that command and what it started, in a few seconds.
  The container goes on, and what the command had changed waits to be imported.
- **A picture or video is never paid for twice by itself** - when OpenAI, Requesty or Gemini Omni gave no answer,
  Row-Bot asked for the same picture or video again, up to twice with OpenAI and Requesty and up to four times with
  Gemini Omni, though it may already have been made. It now asks again only when the provider says it's too busy to
  begin.
- **Google's newest picture models are offered** - Nano Banana 3 and 2.1 were listed for chats and not for pictures.
  Imagen, which Google has shut down, is no longer offered.
- **Pictures in the size you ask** - ask for a picture at any width and height, such as 1920x1080, and Row-Bot asks
  the provider for that size, or the nearest it can make.
- **Recordings end with their reply** - a recording Row-Bot starts now stops when its reply ends, however it ends, and
  its video is saved. A browser recording also stops after an hour, or after 10 minutes with no change on the page.
  When a recording can't be saved to its chat, its video is kept, and the card says where.

### Apps

- **You.com search** - search the web with You.com, off until you turn it on in **Settings › Tools**. A key is optional:
  without one, your searches go to You.com's free service, and the row says so before you turn it on. Thanks to
  @brainsparker. (#1619)
- **SearchApi search** - search the web with SearchApi, which describes its results as Google's. It needs your own key
  and is off until you turn it on in **Settings › Tools**. Thanks to @gabsferreira. (#2262)
- **More apps to connect** - the Apps directory lists 265 apps, up from 107, and apps that moved are listed at their
  current addresses. Apps also searches a newer MCP Registry: about 98,800 servers, up from about 40,100.
- **Install links from an app's website** - an **Add to Row-Bot** link on a web page opens Settings › Apps with **Add
  from link or file** filled in. Nothing is looked up or added until you continue and review the app. A link that
  isn't safe to open is refused and Row-Bot says so, whether it is open or not.
- **Suggested apps that are the right ones** - name an app in a chat and the card offers only that app's own way to
  connect, never look-alikes from other people. If a service has no app of its own, the card says so and offers at most
  two well-kept community servers, marked "Not made by" that service, and none for money, email, files or accounts.
  Ask for your Revolut balance, and it says that the bank offers no app Row-Bot can connect. A community server's card
  always says who made it, and one named after a well-known bank, broker, wallet or payment company says that the
  company didn't, in Settings › Apps too.
  When an app doesn't say it can do what you asked, Row-Bot tells you so and points to its browser.
  Everyday words stay words: "send a plain text email" offers your email, not the app called Plain.
- **Ask in your own words** - "what's on my calendar tomorrow", "post an update in our team chat" or "email Sam
  the invoice" finds the apps that do it, and "upload the report to box" means Box however you type it. Ask for
  something in an app you haven't connected and its card comes first, before its website or a command. While an app
  is still connecting or waits for your sign-in, the chat says so and shows its card.
- **Know when an app is no longer kept up** - archived, deprecated, moved and early access servers say so in search
  and on their pages, are never suggested, and are added only with **Install anyway**. If you have one, **Switch**
  sets up what replaces it, with your agreement, and removes the old one only once the new one works. The old servers
  once made by the MCP project, such as GitHub, Slack and Google Drive, are marked this way too, and show as
  **Community**, not Official. Name one by its exact package in a chat, and Row-Bot says so and offers the current app
  first.
- **Apps that spend your credits ask first** - an app tool that uses your account's credits, such as ElevenLabs
  speech, asks the first time in each chat, and **Connect** says what each choice allows.
- **See what a sign-in allowed** - an app's page lists what its sign-in was given under **Allowed when you signed
  in**, and what is missing, with **Sign in again to allow more**.
- **Clearer app sign-ins** - when a service stops taking an app's sign-in or key, the chat says so at once and shows
  the app's card, instead of waiting two minutes for an empty error. A refused sign-in says why, **Sign in again**
  starts from your earlier choice, and connecting right after signing in waits until it's done.
- **Fix keeps an app's access and says what it is** - **Fix**, **Sign in again** and **Change settings** no longer ask
  what the app can do again. They say what it keeps, such as "Keeps the access you gave it: Ask before changes", and
  show new or changed actions first: a change among them needs approval or is off.
- **Changing one app leaves the others connected** - connecting another app, or allowing one more, no longer ends an
  online app's connection at its next request.
- **Online apps connect again by themselves** - an app that lost its connection, as after a laptop's sleep or a Wi-Fi
  drop, stayed off until you pressed **Fix** or restarted Row-Bot. Now Row-Bot connects it again when a chat or
  workflow next uses it, or a few minutes later. It never repeats what was cut off, and says to check whether it was
  done. Home tells you when an app stays away.
- **All of an app's tools** - Row-Bot reads every page of an app's tools, not only the first, so an app such as
  ElevenLabs offers all of them. After you update, such an app says "Its tools changed since you set it up" once:
  press **Fix** and look over the added tools to keep using it.
- **Reading GitLab's merge requests doesn't ask** - Row-Bot no longer takes "merge request" in a tool's name for a
  merge, so listing and reading merge requests works with **Look things up** and doesn't ask each time. A tool that
  merges still asks every time. If you set up GitLab before, choose its access again once.
- **One unfinished save no longer blocks every app** - when Row-Bot closed, or a save failed, while it was saving the
  apps' shared settings, every app could keep saying **Finishing your last change…**, with **Turn on** missing, also
  after **Retry** and a restart. Row-Bot now goes by the settings that are saved, clears the old save by itself and
  repeats nothing, also when you arrive from 5.5.2 with it. Thanks to @Dripping5384. (#2137)
- **One badly written package no longer hides the others' apps** - when one package listed an app in a way Row-Bot
  couldn't read, the apps of every package went missing without a word. Only that app is left out now, and its
  package in **Settings › Apps** says which one.
- **Apps see Row-Bot's name** - Row-Bot names itself "Row-Bot" to the online apps it connects to, with no version or
  ID, so a service that refuses unnamed programs, such as Algolia, now connects.
- **Large apps install and start** - DBHub and Firebase now install, big apps install in about half the time, and
  setup shows progress with **Stop** while an app installs or checks its files before it starts.
- **Setup asks for what an app needs** - DBHub asks for your database's address before it starts, and keeps it in the
  system keychain because it can hold a password. Google Analytics asks for its credentials file.
- **Removing an app frees its space** - **Remove** deletes the package downloaded for the app, and folders no app uses
  any more are cleared a day later. What npm and uv kept goes with the last app that used it, **Settings › Storage**
  has a line for **Apps**, and **Remove** also works while an app's setup waits for you.
- **An app you turned off says Off** - also when it couldn't connect before, with **Turn on** to try again.
- **Two apps on one address** - a second link on the same address is added under a numbered name, and for a link you
  added before, Row-Bot says you have the app already and takes you there.
- **An app's card always has a way on** - a card that can't load its app says so with **Open in Apps** and **Try
  again**, and an app still starting says **Connecting…**. The apps screens say what each approval level does to a
  change.
- **Only the vendor's own server gets its badge** - an app's name and Official badge follow its address: a connection
  to another server, or one whose address you changed, keeps its tools, access and sign-in, but shows as unlisted.
- **Apps on this computer get their settings** - an MCP server you add with a command such as `npx` or `python` now gets
  the variables and keys set for it. Of your computer's own variables it gets the ordinary ones, such as your folders,
  proxy and certificates.
- **App connections use your proxy** - behind an office proxy, app sign-ins and remote app connections go through the
  system or environment proxy. When you give a key to an app, a custom connection or a custom endpoint over plain
  http:// beyond your own network, the form warns that it travels unencrypted.
- **No false "needs attention" for apps** - Home no longer marks an app whose last change later worked, or every app
  after one app's sign-in. On Apps, **Search online catalogs** is now **Refresh catalogs**.
- **Old app sign-ins leave your keychain** - signing in to an app again replaces its earlier sign-in. The earlier one
  could stay in your system keychain if Row-Bot closed at that moment. Row-Bot now deletes it the next time it starts,
  and **Remove…** with **Also delete saved keys and data** deletes every earlier sign-in and key of that app. A
  sign-in still in use, or one you chose to keep, stays.
- **Apps left by a crash are stopped** - when Row-Bot ends unexpectedly, the next start also stops an app's program that
  a script had started. Before, it could stay behind, mostly on a Mac and on Linux.

### Models And Providers

- **New Claude models on the day they come out** - Row-Bot checks for a newer Claude Code every six hours, so new
  models appear in your Claude plan's list on launch day. The XHigh thinking level is now called **Extra high**.
- **ChatGPT's official sign-in** - ChatGPT has two ways in on one card: **ChatGPT (Codex)**, as before, and **ChatGPT
  (official)** through OpenAI's own **Continue with ChatGPT**.
- **OrcaRouter and MartLLM** - **Add a provider** › API key offers OrcaRouter, a router that passes your requests to
  the company serving the model you pick, and MartLLM, which runs them on sellers' provider accounts, each with a
  **Get a key** link. Thanks to @al-global-tech for MartLLM.
- **TrustedRouter** - **Add a provider** › API key offers TrustedRouter too, a router that passes your requests to the
  model's provider. Its sheet says so before you save a key. Thanks to @philchacko.
- **Grok stays signed in** - Grok no longer shows as signed out once its hour-long access passes, or after a usage
  limit.
- **Connect Trace Engine** - **Add a provider** › On this computer offers Trace Engine, a separate app that runs models
  on your own computers, or online if you set that up in it. Approve a code in its app and Row-Bot adds it to your
  servers, with nothing to type. Row-Bot treats it as over the internet, because the app decides where a message goes.
  Thanks to @Thomaspeel6.
- **Change where your server runs** - **Edit › Advanced › Where it runs** now works on a server you already added. For
  one marked **Over the internet**, Row-Bot no longer treats its models as private.
- **Claude's sign-in finishes on Windows** - signing in to Claude through Claude Code no longer keeps showing as in
  progress after it has worked.
- **A reply that breaks off says so** - when a provider reports an error in the middle of a reply, or its content filter
  stops it, the chat keeps what was written, marked **Cut off**, and says why it ended, instead of showing half an
  answer as if it were finished. The same goes for a lost connection, and for a reply your backup model takes over.
  The words are still there after a restart, and **Resume** goes on from them. Words a content filter stopped stay on
  your screen and are not sent to a model again. A tool call cut in half never runs, so a file is never saved half
  written: the model is asked once to carry on in smaller steps. One the model wrote wrongly goes back to it to write
  again.
- **When Claude takes a reply back** - Claude can stop a reply under its usage rules partway through. As Anthropic asks,
  its words then leave the chat and are saved nowhere, and a notice says why, with **Edit question**, **Switch model**
  and **Try again**. Your question stays in the chat, but your next messages go to the model without it, and the notice
  says so: the chat goes on normally instead of being refused again and again. If tools had already run for it, you
  still see those steps, and the model is told which ones ran.
- **No tool call is skipped** - with servers that give tool calls no id, or the same one again, Row-Bot could leave out
  the second call and stop without a word. The chat then didn't open again, and each new message in it failed. Now every
  call runs, and such chats open and go on.
- **What Ollama has installed can be chosen at once** - models Ollama has on this computer are in every model picker
  as soon as Row-Bot finds them, without pressing **Refresh**.
- **Slow local servers are still found** - an Ollama or other server on this computer that takes a moment to list its
  models is no longer left out of **On this computer**. A Rapid-MLX server's thinking shows apart from its answer.
- **Importing keeps your own API keys** - an import from Hermes or OpenClaw no longer replaces a key you already have.
  To use the imported one, turn on **Replace what you already have**: **Restore my old key** puts yours back. Ticking
  a session, log or cron row copies it into the import's report.
- **Chat at once with a server you just added** - a first message to a model Row-Bot has not checked yet waits for the
  check instead of being refused, and the server shows everywhere without a reload. **Tool calling: On** or **Off** now
  counts over what the check saw.
- **Use any model on your own server** - when a server lists several models, the catalog in Settings › Models says which
  ones are **Not checked yet**. You can star one or make it your main model, and **Check** checks just that one.
- **A clearer first run** - choosing a model at first run opens your first chat with one suggestion, "What can you do
  for me?", and Setup Center says "Every area is optional." The **On this computer** card names Ollama only when it is
  installed or running.
- **A sandbox says when a sign-in has ended** - a sandbox that borrows your ChatGPT or Grok sign-in after it ended
  says it needs signing in again, with **Sign in again**, instead of asking the provider again and again.
- **Links to a setting always arrive** - with no API key saved yet, the links to where one goes now lead to **Add a
  provider** in Settings › Models, instead of the top of the page. A few other links to Settings had the same fault.
- **Stop ends a Gemini reply at once** - with a Gemini model, Stop did nothing until Google answered. It now ends the
  request straight away, as with the other providers.
- **A chat puts its helpers' work together** - in a chat with a code folder, Row-Bot can change files there again when it
  goes on after its helpers have finished. Before, it could only say what they had done.
- **Stop ends the helper a chat waits for** - when Row-Bot waited for a helper, Stop left the helper working. Now both
  end at once. And Row-Bot no longer waits a minute for a helper that can't start before the reply ends, because both
  write in the same folder.
- **Stop while a provider is busy** - when a provider is overloaded, Row-Bot waits before it tries again. Stop now ends
  that wait too, which could last a minute.
- **A silent Gemini no longer holds a chat forever** - when nothing arrives for 10 minutes, the reply ends and says so.
  Before, a workflow could wait on a dead connection until someone stopped it.
- **Slow OpenRouter models are asked once** - when OpenRouter sent nothing for 5 seconds, Row-Bot sent the request again,
  and each one may be paid for. It now waits up to 10 minutes for the answer.
- **A model that thinks too long gets another go** - when a model used its whole reply limit on thinking, the same
  request was sent again, or the reply just ended. Row-Bot now tells the model to think briefly and carry on, once.
  If that runs out too, the chat says so and what you can change. This also keeps long `row-bot run` tasks going.
- **Company gateways that speak Anthropic's API** - a custom endpoint in Settings › Models has an **API format**,
  OpenAI or Anthropic. If a server doesn't list its models, type their names under **Advanced › Model names**. A new
  endpoint's **Where it runs** follows its address until you choose it.
- **A provider's saved key goes only to that provider** - Row-Bot sends it to the provider's own address, whatever
  other address is set on your computer. OpenAI chats now work through a proxy set in `OPENAI_PROXY`; before, they
  failed.
- **Search with an OpenAI model contacts only OpenAI** - it no longer downloads a word list from another server before
  the first search, so it also works where that server is blocked.
- **The model button shows where a model runs** - this computer, a server of yours, or a provider's cloud, in a chat
  and in Settings › Models. A server on another computer has its own icon, and the model list no longer calls it
  local.
- **Free means your own server** - Row-Bot calls a model free only when its server is on this computer or your own
  network. An incognito chat's backup model follows the same rule, so such a chat never moves to a public address or
  to one of Ollama's cloud models.
- **No stray `</think>` in answers** - a model running on your computer could leave the end mark of its thinking in an
  answer, on screen and in the saved chat. It no longer shows or is saved, and code that writes about these marks
  keeps them.
- **A key nobody could check isn't called wrong** - saving a provider's key without internet, or while the provider is
  down, said that the provider didn't accept it. Row-Bot now says that it couldn't check the key and that nothing was
  saved; what you typed stays in the field, so you can try again.
- **Row-Bot says when it can't tell if a model sees pictures** - with a server you added yourself that doesn't say it,
  Row-Bot no longer claims the model can't see images. **Open endpoint** takes you to **Vision input** to turn it on.
- **The first setup searches every model** - with a large provider, search only looked through the first page of its
  models. Thanks to @philchacko.

### Accounts And Chat Apps

- **Google Drive, Docs, Sheets and Tasks** - choose Gmail, Calendar, Drive, Docs, Sheets and Tasks before **Sign in
  with Google**. Row-Bot reaches them through Google's own servers, and a product you left out says so, with **Turn
  on**.
- **Several Google accounts** - Google now has **Add another account**, as X did. Row-Bot can read from all of them at
  once, while a change uses one account, named on its approval card.
- **Sign in to Google from another device** - on a phone, another computer or a hosted Row-Bot, sign in and paste back
  the address Google's page ends on. You no longer need a public HTTPS address.
- **Sign in with GitHub** - enter the short code Row-Bot shows at github.com/login/device, on any device. There's no
  token to make or paste.
- **Composio for Gmail and Outlook** - **Use Composio** offers Composio, a separate service, as a way to connect
  without a Google Cloud or Microsoft app set-up. Nothing changes until you read its notice and turn it on.
- **Accounts all say the same words** - Google, Outlook, GitHub and X, and ChatGPT and Grok in Settings › Models, show
  **Signed in**, **Not signed in** or **Sign-in expired**, with **Sign in again**.
- **Questions with buttons in Slack and Discord** - when Row-Bot asks you something there, the question comes with a
  button for each answer, as in Telegram, and typing your own answer still works. Bold text in Slack no longer turns
  into italics.
- **Telegram pairs like the other chat apps** - after the bot token, press **Get pairing code for Telegram** and send
  the code to your bot. You no longer look up your Telegram user ID.
- **Twilio picks your number** - **Find my Twilio numbers** lists the numbers your account can text from, and you
  choose one instead of typing it.
- **Every picture goes with the reply** - when a turn makes several pictures or clips, a chat app gets them all with
  the reply, up to 10 of each, and says how many more were made. Before, only the last one went. In SMS, the text
  before and after a tool no longer runs together.
- **Pictures in plugin chat apps reach the right chat** - when two pictures were made at the same moment, a chat app
  added by a plugin could send one person's picture to another chat. Each picture now goes only to its own chat, and
  one that can't be saved no longer holds back the others.
- **A chat app's card says how it really ended** - in Telegram, Slack and Discord, an approval card changes to
  approved or denied only once Row-Bot has taken your answer, and the reply under it agrees, in WhatsApp and SMS too:
  "Already answered in Row-Bot: approved.", "⌛ No answer in time, so it wasn't run." or "↩️ Withdrawn, so it wasn't
  run."
- **Restart a chat app from a chat** - ask Row-Bot to restart Telegram, for example, and once the chat's approval
  level allows it, it restarts it with its settings and pairing kept.

### Computer Use

- **A newer Cua Driver** - computer use runs on Cua Driver 0.64.4, and clicks and steps are quicker. If you used
  computer use before, Settings asks you to install it once more.
- **Aim by control, a few steps at once** - Row-Bot can pick a button or field by its number in the window's list,
  find one further down a long page, fill in a field's text directly, and do a few clear steps in one go. Each step is
  still checked, and a password field is never filled in.
- **Menus, lists and pickers that work** - on Windows, an app's flyouts and colour pickers stay open, items in open
  menus and Office dropdowns can be chosen by name, and a scroll goes to the list it aims at.
- **Save, open and upload in one step** - Row-Bot can save a file under a full path, open a file or close a window
  through the app's own windows, choose a menu command by name, and upload files to a web page after naming them to
  you.
- **Works in the dialog an app waits for** - when an app waits for one of its own dialogs, such as a folder picker,
  Row-Bot works in that dialog instead of clicking the window behind it. Confirming a folder picker asks first, naming
  the app and the folder.
- **Stops when it's stuck** - when a window Row-Bot can't use stays in front, it names the window and asks you to
  answer or close it. An app that stops responding is left alone until your next message.
- **Row-Bot lets go of your computer between jobs** - when Row-Bot moves from your apps to other work, "Row-Bot is
  using your computer" goes away after a few seconds and your mouse no longer pauses it.
- **Row-Bot sees the page it's working on** - a model that can read pictures now gets a picture of the browser page or
  app after each action. It was meant to since 5.3, but the picture never reached the model. On Windows, Row-Bot looks
  at an app's own window, not a tooltip in front of it.
- **Row-Bot knows when its typing went nowhere** - on Windows, when a list of files has the keyboard instead of a text
  box, Row-Bot now notices, and checks or opens the box before it goes on. Before, it could think it had typed a new
  file name and press Enter, which opened the file.

### Voice

- **Say to run** - give a workflow or a skill up to three short phrases under **Say to run**. Said on its own in Talk,
  a phrase starts the workflow or uses the skill.
- **Your ElevenLabs voice for files and videos** - with ElevenLabs chosen in Settings › Voice, voice files and a
  video's narration use your ElevenLabs voice. Row-Bot first says how many characters go, in which voice and for what.
- **Your chosen microphone is the one listening** - Talk, Live voice, the wake word and Dictate open the microphone
  you chose whenever it can be opened, and a speaker or microphone you change while one is opening stays changed.
- **Live voice** - it says **Connecting…** until the call is up, reads out an answer from helpers that finish after
  your turn, and its Realtime voice can be changed from a chat, with **Undo**.
- **Talk starts smoothly** - the first Talk of a session no longer stalls the rest of Row-Bot, and **Show details**
  splits a reply's time between hearing you, thinking and speaking. A broken voice note or sound file can't stall
  Row-Bot.
- **ElevenLabs' newer voices** - ElevenLabs announced the end of its older ready-made voices for 31 December 2026.
  Row-Bot now offers the ones ElevenLabs suggests in their place, and a voice you chose moves to its replacement. They
  need a paid ElevenLabs plan. Thanks to @aivoicedb-dev.
- **Talk after a short break** - when voice loses its connection for a moment, Row-Bot tries for about 20 seconds to get
  it back. Captions show again, and mute, a pause and a held button stay as they were. If Talk ends all the same,
  pressing **Talk** starts it again at once; it could be refused for minutes.
  Before, captions could stay hidden and mute could be lost. An approval card that waited says that it needs a tap on
  **Approve**.
- **End voice stays on the screen** - on a phone, the last buttons of the voice bar could be cut off, **End voice** among
  them. They now share the row.

### Learning

- **No change used on a test too small to tell** - Learning no longer marks a change Ready, or uses it by itself, when
  its test came from too few chats: it shows **Too small a test to tell**, and is tested again as you do more work
  like it.
- **Turn a lesson on again** - a lesson or way of working you turned off can go back into use with the test it passed,
  with **Turn on again**. When the chats it was learned from are gone, it says so and stays off.
- **Hugging Face stays signed in** - when Hugging Face is busy or failing, Learning keeps your sign-in, and the
  training run can be tried again.
- **Learning's monthly limit counts every cloud model** - including the ones Ollama runs in its own cloud. With **No
  model calls**, or once the limit is reached, Learning sends nothing to a cloud model. In 5.5.2, Ollama's cloud
  models were treated as local, so the limit didn't stop them. Calls made to one earlier this month now count, so the
  month's figure can be higher after updating.
- **Certificates for the training engine** - the Learning training engine's lock carries a current certifi. Thanks to
  @anu-agent.

### Shopping And Payments

- **Buy fills the basket, you pay** - with Payments off, **Buy** on a product card has Row-Bot put the product in the
  shop's basket in its own browser and stop at the checkout. **Open checkout** shows that page, where you finish and
  pay yourself.
- **Prices in another currency say so** - with a budget such as "under £150", a product priced in another currency
  says it wasn't compared with your budget.
- **"Show me pictures" shows the products** - after Row-Bot finds products, asking to see pictures draws the product
  cards again with their photos.
- **A drawing is never a payment approval** - a button such as Approve, Pay, Send or Buy that a reply draws with an
  amount has a line under it: "Drawn by the model in its reply. Payments are approved only on Row-Bot's own card." The
  amount counts however it is drawn, also in a chart or table or with its currency beside it.
- **Pause payments from a chat** - with the Payments preview on, ask Row-Bot to stop all payments and it pauses them,
  as **Pause payments** in Settings › Payments does. Only you can resume them, there.

### On Your Phone

- **Chats and Home open at once** - Chats shows the chats Row-Bot already knows right away and then brings the list up to
  date, and Home no longer loads again each time you come back. They stay quick when you tap from chat to chat.
- **Chats open faster** - Row-Bot asks for a chat the moment you tap it, and coming from a long chat costs less time than
  before. Back brings you to the same place in Chats, also far down the list.
- **A calmer, tighter look** - text, icons and buttons on a phone are smaller and the same size everywhere, on one
  background, with a box only around what needs you. The filters in Chats, Files, Workflows, Knowledge and Apps
  are icons, and the chosen one says its name; in Skills, one icon opens the list of filters. Sheets and menus follow
  the same sizes. Everything is as easy to hit as before. In **Apps**, the other filters are inside the search box once you type, and **Advanced** is in the header's **⋯**. Who made
  an app, whether it is out of date and what it may do still show without a tap. In a chat, the message field is one
  row until you type, and a new chat's suggestions are names: a tap puts the whole message in the field to read first.
- **Your phone's text size** - on an Android phone, Row-Bot now follows the text size set on the phone, larger and
  smaller, in browsers that offer it. At the normal size nothing changes. With large text, names take a second line,
  times go under names and search hints are short, so nothing is cut or printed over something else. Lines grow with
  the text, so they don't run into the next in chat titles, steps, question cards or the help under settings. With
  small text, everything stays as easy to hit.
- **A tap does what you saw** - when an answer ends just as you press **Stop**, your unfinished message is no longer
  sent, on the computer too. On a phone, a tap on **Keep going** as you type the first letter doesn't send it, and a
  second tap on **Send** doesn't turn **Keep going** on.
- **Buddy knows when a reply has failed** - when a provider went away or a sign-in ran out in the middle of a reply,
  the chat said so, but Buddy could go on saying "Thinking" for up to two minutes. Now it stops at once.
- **Buddy's picture doesn't blink out** - back in a chat, after another you left at once, Buddy's small picture beside
  the answers could be missing for a moment. Row-Bot's own mark now stands there until it comes.
- **Chats hold still while your projects load** - on a phone, the projects above the chats could come a moment after
  them and push them down, so a tap or a long press landed on something else. Their place is now kept from the start.
- **A long press counts on a busy phone too** - when the phone was slow just as you pressed and held a message or a chat,
  its menu could stay closed. It now opens as you lift your finger.
- **A tap elsewhere wins over a new chat** - on a slow phone, a chat started from Home could still open just after you
  had tapped Chats or another page. You now stay where you went, and Row-Bot answers in the new chat.
- **No message without its file unnoticed** - when a file couldn't be attached, its tile says why in full, and Send
  asks before your message goes without it.
- **A message from Home always starts its own chat** - over a slow connection, a message sent from Home could open a
  chat you were already using, and the message was lost. It now always gets a new chat, or stays on Home with a line
  that says why. If you go elsewhere while the chat is made, the message still goes, and a notice opens it.
- **Unsent text survives** - what you've written and not sent, on Home or in a chat, is there again after a reload or
  after your phone closed the app. As before, Row-Bot saves a chat's unsent text and shows it on your other devices.
  Home's box stays in that browser. Signing a device out clears what was only there, and the page after it says so.
- **An incognito chat's unsent text stays with you** - it now stays in the window you wrote it in, also after a reload,
  and goes when you send it, close the window or delete the chat. In versions 5.3 to 5.5.2 this text was saved on
  Row-Bot's computer and shown on your other signed-in devices. From 5.6 it isn't. Text saved that way isn't lost: the
  first window that opens the chat takes it, and then Row-Bot deletes its copy. What nobody opens within 30 days of the
  update is deleted. The same goes for the text of a chat you turn incognito. Backups made earlier still have their
  copies.
- **No false warning after a restart** - a chat no longer says another client changed your text when nobody did. When
  you did change it somewhere else, Row-Bot asks in plain words which text to keep.
- **A small Waiting strip** - with more than one wait in a chat, each is one line with its state, and a tap opens its
  card. The ones with a time come first, soonest on top. With more than two, one line says how many, with **Show**.
- **Nothing covers the buttons at the foot of the screen** - on a phone, notices, Buddy's strip and the offer to
  install no longer lie over buttons such as Home's Ask box, and they stay clear of the keyboard and readable with
  large text. A notice waits while an approval or a question is on the screen, and **Close** stays in reach in
  Learning's **Starting model** sheet. In **Add resource**, **Create** has a row of its own and no longer lies over
  the fields, and a form that fills the screen keeps its buttons above the keyboard.
- **Home says what runs, and lists a busy chat once** - Home no longer says "All quiet." while Row-Bot answers in a chat.
  A chat listed under **Now** isn't in **Recent** a second time, so Recent shows the next ones.
- **Buddy's suggestions open on a phone** - **Review draft** opens the draft, and **Open For you** takes you to a list
  on Home, there while something waits. A suggestion is ticked off only once its draft has opened. In 5.5.2 the draft
  didn't open and the suggestion disappeared.
- **Small things put right** - a picture you open can be zoomed: press it, or **Zoom in**. A model that can't use tools
  offers **Switch to Chat only** where it says so. A custom endpoint asks for a name and the server's address, with the
  rest under **Advanced**. In Settings › Skills, a new skill opens once it is saved, **Say to run** is on the skill's
  page and saves with Enter, and the filters are there before you search. A video or picture no model could look at no
  longer shows as watched.

### On The Computer

- **Restoring a backup gives back that backup** - a restore could mix what you did after the backup into the restored
  chats, workflows and memories, and damage some of them. Now what you get is the backup as it was made, and the copy
  set aside beside it has everything up to the restore. If the computer stops in the middle, the next start finishes
  the restore; if a file is in use, Row-Bot says the restore failed and your profile stays as it was. The same goes
  for moving Row-Bot to another computer.
- **Damage from an earlier restore is found** - if you restored a backup before this version, Row-Bot checks your chats,
  workflows, memories and other data once, in a quiet moment. If some of it is damaged, Monitor says so and Settings ›
  Storage says what to do. Row-Bot repairs nothing by itself.
- **When Row-Bot can't start, it says why** - if its data is being compacted, or a restore can't finish because another
  program holds a file, a message says so and Row-Bot closes. Before, it said **Loading** and then opened a page that
  didn't answer.
- **Ask Row-Bot from your code editor** - Claude Code, Cursor, Codex and Zed can ask Row-Bot, search its memory and
  list your chats. Connect one in Settings › Devices & remote access › **Editors**.
- **Copy diagnostics for a bug report** - Settings › System › Logs has **Copy diagnostics**. It shows the whole text
  first, with keys, emails and your home folder hidden, and sends it nowhere.
- **The connection holds** - on Windows, a tab closed or reloaded at the wrong moment no longer stops Row-Bot taking
  connections. Home says **Reconnecting…** with **Try now** when Row-Bot stops answering, and if part of the window
  fails to load at start, Row-Bot reloads once by itself and then says so with **Try again**, in Safari and on an
  iPhone too.
- **Deep data folders on Windows** - with Row-Bot's data folder deep in other folders, plugins, apps, containers,
  Row-Bot's browser and Run on this computer now start, and a chat's own copy of a code folder can be made from deeper
  folders than before. Where a path is still too long, Row-Bot says which folder to move before anything is
  downloaded.
- **Installing over an open Row-Bot** - the Windows installer now closes Row-Bot and opens the version it installed.
  Before, the earlier version stayed open, or opened again, until you quit it once more. If Row-Bot can't be closed,
  the installer says so and changes nothing. Windows' Apps list shows the right version after a background update too.
  On Linux, `install.sh` says when an earlier Row-Bot is still running.
- **A project's own browser tests** - commands Row-Bot runs no longer point Playwright at Row-Bot's own browsers, so
  your project's tests find the ones installed for them. A folder you chose yourself is kept.
- **Fewer interruptions from Row-Bot's own checks** - a reply that only describes a file your program writes no longer
  gets a second turn saying the file isn't there. A model that twice doesn't say what it's doing isn't asked a third
  time.
- **Links that land where they say** - in the command palette, "Toggle Context" is now **Conversation details**, and
  the **End-of-day wrap** has a time picker for the end of your day.
- **Fewer "isn't responding" errors** - on a very busy computer, Row-Bot waits longer before an action gives up.
  `row-bot --quit` with no Row-Bot running does nothing, and copies Row-Bot keeps of your files are no longer
  overwritten by another made in the same second.
- **An earlier Row-Bot still open after an install** - on a Mac, **Move to Applications** now closes the open Row-Bot
  before it replaces it. Before, the earlier one went on with the new version's files, and its chats and settings
  failed. On every system, opening a newly installed Row-Bot while an earlier one still runs asks to restart into the
  new one. If you drag the new app into Applications yourself, quit Row-Bot before you replace the app.
- **Quit on a Mac** - Quit no longer opens your browser on a page that is already gone. It also checks that the window
  and the Row-Bot it closes are still Row-Bot's own programs. When it can't be sure, for example after the app was moved
  while it ran, it asks Row-Bot to close instead.
- **The public tunnel after a crash** - when Row-Bot ends unexpectedly while its ngrok tunnel is still opening, ngrok
  no longer stays behind: it ends with Row-Bot on Windows, and the next start stops it on a Mac and Linux. Before, it
  could keep running, and ngrok could then refuse a new tunnel.
- **Settings › Storage says more** - its sizes are up to date when you open the page again, and **Free up** on Backups
  says that copies of your memory go by themselves after 30 days. On a phone, Learning has its name and a way back.
- **Background programs in more places** - on an old Linux kernel, and in some containers, starting a server failed
  at once with exit code 126 and no reason. It now starts, after the same approval as before, and Row-Bot says that it
  isn't isolated there: a program that detaches itself can keep running after you stop it.
- **An invitation on its own** - `row-bot access invite` prints only the invitation.
- **A stopped `row-bot run` writes its files at once** - stopped with SIGTERM, a run first waited for the model's
  answer, for minutes if it never came. It now ends the request or command, and writes its files after 5 seconds at
  most; a second signal skips that wait. Ctrl+C, and Ctrl+Break on Windows, do the same and exit with code `4`. Before,
  they left no files.
- **File edits on Fedora and other SELinux systems** - on Linux with SELinux, Row-Bot refused every file edit, and
  some of its own settings, because of the label SELinux puts on each file. Edits now save; a file whose label was set
  by hand is still left as it was.
- **`row-bot run` keeps its recordings, and a Stop is final** - a recording still running when a `row-bot run` task
  ends is saved before the command exits; it waits up to 15 seconds, and Ctrl+C skips the wait. After a Stop or the
  run's time limit, Row-Bot no longer asks the model again or sends an answer that came after it.
- **`row-bot run` can look at pictures on your own endpoint** - add `--sees-images` when the model at `--base-url`
  takes images. Before, the agent was always told that it can't see any. The pictures go only to that endpoint.
- **`row-bot run` commits when Git has no name** - a Hands-off run whose task asks for a commit left its work
  uncommitted on a computer where Git has no name and email. It now makes that commit as "Row-Bot" with a placeholder
  address, and says so in its answer and in `summary.json`. A name Git already has is always used, and Git's settings
  don't change. Chats and workflows never do this.
- **A page comes back by itself, complete** - a page left open while Row-Bot restarts, or opened before it is ready, no
  longer waits for a reload or misses parts of the sidebar.

### Privacy

- **Model downloads no longer report usage.** From 4.7.1 to 5.5.2, some downloads, and Learning, told Hugging Face your
  PyTorch version and which AI coding agent had started Row-Bot, if any. ModelScope got an ID that stayed the same on
  your computer. None of this included your chats, files or memories.
- **Another computer reading your documents is named** - Row-Bot now tells you when a model on another computer will
  read your document. Versions 5.1 to 5.5.2 waited for you to start, but could wrongly say everything stayed on this
  device.
- **Row-Bot says where your words go** - memory clean-up, memory import, Keep going, Learning and Settings › Models
  say "on this computer" only for a model that runs there. For your own server or a provider, clean-up and import name
  it and say your words are sent there.
- **Row-Bot's browser stays out of your Microsoft account** - where Edge is the browser on your computer, Row-Bot's
  own browser no longer signs itself in to the Microsoft account Windows or Edge uses.
- **Cua sends no usage data** - computer use always runs the Cua Driver with its own usage reporting and update check
  off.
- **A deleted chat's words leave the disk space too** - Row-Bot now overwrites what a deleted chat leaves in its chat
  database, about half a minute after you delete it, or the next time it's idle when there is a lot. The first idle time
  after the update does it for chats you deleted before 5.6. If that database is larger than 256 MB, small pieces
  of deleted chats can stay in it. Backups and other copies you made still hold deleted chats.
- **Google's data stays out of Learning** - once Google results come into a chat, nothing more from that chat goes to
  Learning, and what Learning kept from such chats before 5.6 is deleted.
- **Remove really removes a key** - in Settings, **Remove** beside a saved key, token or password asks once, then deletes
  it from your keychain and stops using it at once. Before, some keys stayed in use until you pressed **Save** too, and
  a provider's cleared key was still kept in the keychain. If your keychain refuses, Row-Bot says so and shows the key
  as still saved. Removing a running channel's token stops the channel. After **Save**, the form closes and the key you
  typed leaves the page.
- **Removing a server removes its key** - removing a custom endpoint, or a server of your own under **Apps**, now deletes
  its saved key as its question says. The key used to stay in your keychain. If your keychain refuses, Row-Bot says so
  and you can remove it again. Keys left by endpoints you removed earlier are deleted at the next start.
- **A deleted sandbox leaves nothing unsaid** - if another program is using one of its files, Row-Bot tries again for a
  moment, then says what stayed and where, and deletes it at its next start. It says so too when your keychain wouldn't
  delete the sandbox's keys.

### Security

These faults were in 5.5.2 and earlier. 5.6 fixes them.

- **No means no** - if you switched a chat to Hands-off while an approval card waited and then pressed **Deny**, the
  action ran anyway.
- **A chat can't get around its own approval level** - at Ask or Block, Row-Bot could make, change or start a workflow
  that ran at a looser level, or pass work to another chat with a looser level or to its goal, without your yes. Work it
  starts is now never looser than the chat it comes from, unless you approve it. At Block it is refused.
- **File changes that never asked** - even at Ask and Block, Row-Bot could save or edit files in your workspace, save
  charts and exports, undo its changes in a code folder, or give a helper a folder you hadn't added, without asking. Some
  commands that change things or show keys counted as only reading. All of these now follow the chat's approval level.
- **Git's own files** - a file edit could write inside a `.git` folder, which can make Git run a program later.
- **Allow in this chat** - a yes to one small command also covered commands that replaced, emptied or moved your files,
  or wrote outside the folder. Commands that change existing files now need a yes of their own, which then covers that
  folder, and one that writes outside it asks each time.
- **Your workspace, code folders and home folder can't be deleted** - a command could delete or empty one of them, at
  Hands-off without asking. Row-Bot now refuses that in every chat, at every level.
- **Sandboxes don't get your GitHub sign-in** - commands in a sandbox could use the GitHub sign-in on your computer. They
  no longer get it, unless you choose **Lend your GitHub sign-in** in that sandbox's **More** menu (Settings › Data ›
  Sandboxes).
- **Apps don't get Row-Bot's own keys** - an app added with a pasted setup could ask for Row-Bot's own keys without the
  review saying so, and apps in a sandbox could use your sign-ins. A pasted setup is now added without those keys, the
  review names what it asked for, and apps in a sandbox no longer get your sign-ins.
- **Documents wait for your yes** - after a retry, a restart or a change of model, a document added before 5.0 that hadn't
  been fully read could go to a model on another computer without asking. Row-Bot now says who would get it and waits
  for your yes.
- **Spoken approvals** - in Talk, a "yes" could count before Row-Bot had said what a card asks for, when an earlier card
  was answered or an answer was stopped midway. This only concerned small actions that can be undone. A yes now counts
  only after the card's own words.
- **Backups leave an app's keys out** - a backup could hold, in readable text, a key you had typed for a server of your
  own. See **Look at older backups** below.
- **Replaced text stays out of Git** - when you saved a file in a code folder's panel or imported a container's changes
  there, Row-Bot kept the text it replaced beside the file, and Git took it for new files. **Commit changes** could
  commit it, with a key you had just taken out. Git now skips those copies. See **Look in your code folders** below.

### Before You Upgrade

- **Look at older backups** - if you added your own server under **Apps** with a key and made a backup with 5.0 to 5.5.2,
  that file may hold the key in readable text. Delete the old backup and make a new one. If you shared it or keep it
  online, replace the key at its service. Backups made with 5.6 leave it out.
- **Look in your code folders** - if you saved files in a code folder's panel, or imported a container's changes there,
  with 5.5.2 or earlier, look there for folders named `.row-bot-edit-recovery` before you commit. They hold older text
  of those files. If one was already pushed and held a key, change that key.
- **After restoring a backup, check your own apps** - keys are never in a backup, so type them again. In an app you added
  yourself, headers and variables come back empty too. It can say **Ready** without its key if the backup was made
  before Row-Bot's next start. Remove it, then add it again.
- **Goal mode is now Keep going** - the goal card, its turn and time limits and **Most rounds for a goal** in Settings
  › Models are gone. An unfinished goal carries on with no limit. With a paid model, watch the cost in the Keep going
  row, and press **Stop** when you have what you need.
- **Ask now asks before Row-Bot changes a file** - at Ask, saving, replacing, editing or copying over a file in the
  workspace shows a card, and Block refuses it. In a code folder, Ask still lets Row-Bot edit files without asking. On
  Auto, the reviewer decides on changes to files that are there.
- **Deleting folders** - Row-Bot never deletes the workspace, your home folder or a folder that holds them, at any
  approval level. A folder in the workspace is deleted with what is in it, on one card that names it and counts the
  items, and on Hands-off without a card.
- **Account words changed** - for your accounts in Settings › Apps, and for ChatGPT, Claude and Grok in Settings ›
  Models, Connected is now **Signed in**, Not connected **Not signed in**, Needs reconnecting **Sign-in expired**, and
  Reconnect **Sign in again**. API keys and model servers still say Connected.
- **Google goes through Google's own servers** - Gmail and Calendar keep working without signing in again, unless
  Google refuses an older client: then Row-Bot says what is missing, a client from **Quick setup** and a new sign-in.
  Each product's server must be on in your Google Cloud project: if one isn't, its row says so, with **Turn on**.
- **Disconnecting Google deletes more** - it deletes the Google results Row-Bot kept, and Google-only memories unless
  you untick that box.
- **Some things cost more on paid models** - a model that sees images gets a picture after each browser or computer
  step; watching a video sends it frames; the finished-video check makes one more vision call; ElevenLabs narration
  spends your ElevenLabs characters. Each runs on the model or service you chose.
- **Computer use needs Cua Driver once more** - if you used computer use, install Cua Driver 0.64.4 from Settings, a
  download.
- **Imagen is gone** - Google shut it down. If you chose an Imagen model for pictures, choose another.
- **Gateways set on your computer** - Row-Bot no longer follows `OPENAI_BASE_URL`, `ANTHROPIC_BASE_URL` or similar
  settings with a provider's saved key. To chat through a company gateway, add it in Settings › Models as a custom
  endpoint. The cloud search model and pictures with an OpenAI key go straight to OpenAI.
- **Who pays for OpenAI** - Row-Bot no longer sends `OPENAI_ORG_ID` or `OPENAI_PROJECT_ID`. If you set them to choose
  who pays, an older key that works in several organizations now bills your default one. To bill another, create a key
  in the project that should pay, and save it in Settings › Models.
- **Some Learning changes wait again** - a change marked Ready on a test too small to tell goes back to waiting until
  it is tested again.
- **Copies Row-Bot deletes** - the second copies of documents, 30 days after you set them aside in Settings › Storage;
  copies of documents you removed, 30 days after you update; packages of apps you remove, and unused ones a day later;
  earlier app sign-ins in your system keychain; the backups Row-Bot made of your memory before a clean-up review or
  the first Dream Cycle, 30 days after they were made, or 30 days after you update for copies an earlier version made;
  a damaged list of documents and an earlier search index it set aside, 30 days after you update, unless that index has
  the last text of a document you didn't remove; and what Learning kept from chats with Google results.
- **Words that moved** - XHigh is **Extra high**; a code folder's sandbox is its container; ChatGPT's existing sign-in
  is **ChatGPT (Codex)**; **Search online catalogs** on Apps is **Refresh catalogs**; Settings › Memory and Settings ›
  Documents are **Memory & documents**; the search model is in Settings › Models; wiki rebuild is in Settings › Memory
  & documents.
- **Defaults that changed** - an imported key no longer replaces yours unless you choose; payments from an app's view
  ask on Hands-off; at Ask, a read-only command that reaches outside the workspace asks, and on Auto the reviewer
  decides; app tools that spend credits ask once per chat; a browser recording Row-Bot starts stops after an hour, or
  after 10 minutes with no change; Row-Bot checks for a newer Claude Code every six hours.
- **Going back to 5.5.2** - sandbox workflows that moved to the new outboxes don't deliver in 5.5.2, and **Add to
  Row-Bot** links on web pages do nothing there.
- **Row-Bot's browser on Edge no longer signs in to your Microsoft account by itself.** Sign in once in Row-Bot's
  browser if a site needs it.
- **Telegram's user ID is optional.** An existing set-up keeps working.

### For Hosts

- **No breaking changes or new host settings.** Existing setups, data volumes, ports and environment variables for
  hosting work as before. The recommended size is unchanged.
- **Provider addresses set as environment variables:** Row-Bot no longer follows `OPENAI_BASE_URL`,
  `ANTHROPIC_BASE_URL`, `OPENAI_ORG_ID`, `OPENAI_PROJECT_ID` or similar. If you or an owner set one on the container,
  the owner adds the gateway in Settings › Models as a custom endpoint instead.
- **Signing in to Google on a hosted Row-Bot:** the owner pastes the address of the last page back into Row-Bot, so a
  Google client no longer has to list the server's address.
- **ChatGPT on a known host:** the sign-in stays the one with a code. OpenAI's official sign-in is offered only on the
  owner's own computer or server.

---

## v5.5.2 - Buddy Shows Where Row-Bot Works, Computer Use That Really Types, And Easier Connections

Row-Bot 5.5.2 lets you see what it does on your computer. When it uses an app, Buddy shows where it will click before
it clicks, and its pill has Stop. On Windows, computer use now really types and draws. On a Mac, its two permissions
are one guided step. Google, Outlook, Slack, Discord and Telegram are quicker to connect, and Documents are easier to
find. 5.5.2 arrives through background updates. On a Mac, if the Updates page keeps loading after the restart, reload
it. A browser tab left open over the update may say "This window is out of date. Reload it to continue.": reload it
once.

### Buddy Shows Where Row-Bot Works

- **See it before it happens** - when Row-Bot uses an app on your computer, Buddy shows on your screen what it's about
  to do. A spark moves to the place it will click and becomes a ring around the control. Buddy says the step
  ("Clicking "Edit""), shows the words it will type beside the field, and adds short notes and cards beside the
  window. An amber ring means it's waiting for your OK. The layer never takes a click or the keyboard, and it closes a
  few seconds after Row-Bot is done. Motion (Calm, Normal, Lively) sets the pace, and reduced motion keeps it still.
- **Buddy's pill, with Stop** - at the top of the screen, the pill says what Row-Bot is doing and has a Stop button.
  When Row-Bot waits for a plain yes or no, the pill asks with Deny and Approve. Row-Bot itself can't press them.
  Wherever the pill can't show (Row-Bot in a browser, Linux), the slim Stop bar still does.
- **A peek when a reply is done** - a finished reply shows one short line beside the desktop pet ("Done: …"), which
  fades after a few seconds. Click it to open Buddy's bubble and read the reply. Approvals, questions and problems
  still open the full bubble at once.
- **"Show me where"** - ask how or where to do something yourself and Row-Bot marks it on screen with numbered steps:
  circles, boxes, arrows and labels. It clicks and types nothing. The marks go when the window moves, closes or is
  covered, and Show again brings it forward and draws them afresh. If it can't, it says why.
  You can keep using the mouse meanwhile: marks don't wait for you, and each goes where its control is now.
  (#1511, #1525)
- **Talk from the pet** - the microphone in Buddy's bubble starts Row-Bot Voice in Buddy's chat. On a Mac, with push
  to talk on, hold Control + Option + Space, Control + Shift + Space or F13 to talk. It needs no permission.
- **Buddy steps aside** - Row-Bot's clicks pass through the desktop pet, and the pet hops clear of where Row-Bot is
  about to click. On Windows it hides while another app has the whole screen.
- **The same ring in Row-Bot's browser** - the Browser pane rings the control Row-Bot is about to use, on the desktop,
  in a browser, on a phone and in server mode. It stays a moment after a quick step, then fades. (#1511)
- **Mouths that follow the words** - Buddy's mouth follows the sounds it says ("oo", "ee", "ah"), worked out on your
  computer. A new look paints two more mouth shapes, so New look makes nine image requests and says so before it
  starts. Older looks keep their one open mouth.
- **Minimal** - a new look with a calm orb in place of a character. Choose it in Settings › Buddy › Look.
- **Pictures** - Buddy's layer is never in the pictures the model sees. It is on your screen, so screen recordings
  show it, Row-Bot's own included.
- **Fixed: the pet jumping on click** - on Windows displays scaled above 100%, the desktop pet jumped toward the
  top-left of the screen when clicked or moved. This came in with 5.5.0. (#1450)
- **Fixed: Buddy flickering as its bubble opens** - the desktop pet jumped or blinked for a moment each time its
  bubble, peek or right-click menu opened or closed. Now Buddy stays exactly where it is, and the bubble eases in and
  out beside it, or just appears with reduced motion. Popping Buddy out no longer flashes a white box. (#1506)
- **Fixed: Buddy on two screens (Windows)** - dragged between screens with different scaling, Buddy stays under the
  cursor. Buddy is also put on top again each time it shows. (#1512)

### Computer Use

- **Typing and drawing that really happen on Windows** - drags are real mouse drags now, so drawing in apps like Paint
  works, and typing goes in as real keys while the app is in front. Row-Bot reads a field back after typing it,
  giving a busy app such as a web page's editor time to take all the keys. It says so when the words aren't there,
  instead of saying it's done. (#1490)
- **Nothing lands in the wrong window** - on Windows, before a mouse click or a drag, Row-Bot checks that the app is
  the window under the pointer. If another window is in the way, it stops and names it. Typing stops at once if
  another window takes the keyboard, and Row-Bot says how much of the text arrived and where the rest went. (#1511)
- **Fixed: menus and messages (Windows)** - Row-Bot carries on in a submenu instead of saying the click failed, and
  reads what a message box says. When an app stops responding, it says so and stops instead of trying on. The submenu
  and message fixes pass our tests but haven't been tried in a real app yet. (#1514)
- **Known limit** - in Paint, Row-Bot usually doesn't see the dialog that Edit colours opens. (#1514)
- **Ctrl+A and other shortcuts in newer Windows apps** - they now work in apps such as the new Notepad. (#1511)
- **File windows of Edge and Chrome (Windows)** - when a page's upload button opens Windows' own Open window, Row-Bot
  now sees it, types the file's path there and goes back to the page when it closes. Before, it looked for the window
  in the wrong place and went on pressing the page behind it.
- **Apps in full screen on a Mac** - Row-Bot switches to an app that is in full screen or on another desktop, also
  when the app has minimized windows on your desktop, and Buddy's pill and marks show there too. If macOS doesn't
  switch, Row-Bot says why and what to do. When the app also has a window on the desktop you're on, Row-Bot uses that
  one and says which. A Stop button always shows on the desktop Row-Bot works on; if it can't, Row-Bot does nothing
  there. (#1511, #1525)
- **Esc stops Row-Bot on a Mac you control remotely** - Esc pressed through a remote desktop such as Screen Sharing
  now stops computer use, as Esc on the Mac's own keyboard does. Before, it only paused it.
- **Asks first where it can't read the buttons** - Row-Bot now asks before a click or Enter in a window whose
  buttons it can't read, such as a remote-desktop window, since that click could send, pay or delete something.
- **macOS permissions, easier to follow** - Restart to finish, pressed in Settings, brings you back to Computer use
  there, so you see it is done. When a command that scripts another Mac app doesn't return, its step says that macOS
  may be asking for permission on the Mac's screen. (#1525)
- **The right picture when Row-Bot asks** - "Let Row-Bot use Notepad" no longer shows a picture of the app used
  before. (#1511)
- **One app at a time** - approving an app covers that app in the chat, and the card no longer offers "Allow in this
  chat", which covered every other app too.
- **Menus and dialogs** - computer use follows a menu or dialog that opens, such as Save As, and a window that closes
  is reported as closed, not as an error. (#1473)
- **A dialog's buttons come first** - when an app asks something in its own window, such as Paint's "Do you want to
  save your work?", Row-Bot sees that question's buttons first, however many controls the rest of the window has.
  (#1509)
- **App names you know** - Buddy's pill, approvals and Row-Bot's replies say "Paint" and "Microsoft Edge", not
  "mspaint" and "msedge". When only the app itself says its name, the approval shows its program too: "Acme Notes
  (acme.exe)". (#1509)
- **Uploading big files** - in its own browser, Row-Bot can now upload files of any size, several at once, such as
  videos. It stopped at 50 MB before, and several files together failed without a reason. A page on this computer or
  your own network still takes up to 50 MB at once, and Row-Bot says so.
- **Long web pages** - in its own browser, Row-Bot now reads the part of a long page that's in view first, so scrolling
  down brings the links and buttons there. The buttons of a dialog or cookie banner over the page come first. (#1509)
- **Easier permissions on a Mac** - setup has a new step, Allow on this Mac. Each missing permission has its own
  Allow, which shows macOS's own prompt, and a live checklist ticks itself as you switch each one on. If you said no,
  press Allow again: it also opens the exact System Settings page. macOS asks once more the first time Row-Bot looks
  at the screen, about skipping the window picker: press Allow. If Row-Bot needs a restart to use a permission,
  **Restart to finish** does it, checks the setup, and opens the chat that was waiting, which carries on by itself.
  If Row-Bot isn't in a list, the step shows how to drag it in. (#1491, #1511)

### Easier Connections

- **Google in three steps** - setting up Google now uses Google's Personal mode. Open Quick setup, paste the Client ID
  and secret Google shows, and sign in. There's no unverified-app warning. If you allow only Gmail or only Calendar,
  Row-Bot keeps that, and you can allow the other later. A client made the older way says the date its sign-in ends.
  (#1470)
- **Setup steps first** - a Google account that isn't connected shows only its setup steps; what Row-Bot may do with
  Gmail and Calendar comes once you're signed in. An app you can also chat from, such as Slack, says which way is which.
- **Outlook in one step** - Outlook signs in with Row-Bot's own Microsoft app, so there's nothing to register first.
  Your own Microsoft app is still an option, under the sign-in. Row-Bot talks to Microsoft directly. A work or school
  mailbox may need your Microsoft 365 admin to approve Row-Bot first. (#1472)
- **Slack from a ready-made app** - Connect Slack opens Slack's new-app page with Row-Bot's settings already filled
  in. When you save a bot token, Row-Bot checks it with Slack once and says which workspace it reaches. (#1475)
- **Discord** - Row-Bot builds the invite link from your bot token, and a bot that can't start says why. The typing
  indicator shows again. (#1480, #1453)
- **Telegram** - your bot token is checked with Telegram when you save it, and finding your user ID is one plain step
  with a link. (#1481)
- **Sign-ins that stop working** - when Google or Outlook stops accepting Row-Bot's sign-in, its mail and calendar
  watchers pause until you sign in again. The account shows once in Needs you with a Sign in fix. Disconnect now links
  to the page where you remove Row-Bot's access at Google, Microsoft or X. (#1477)
- **Needs you settles** - a failed workflow can be dismissed, and carrying it on in its chat settles it. Signing in to
  Google or X again clears its warning at once. (#1455)

### Documents And Knowledge

- **Documents from Knowledge** - Home › Knowledge has a Documents button, and an empty memory map offers Add
  documents. (#1489)
- **Removing a document** - the bin on its row asks once and removes it there. The open page updates at once: it says
  Removed instead of Completed, the searchable count goes down, and the status filter has Removed. (#1466, #1504)
- **The documents list** - your newest documents come first, the panel to process a batch goes when you cancel it, and
  when a batch needs a model you choose it right there. (#1504)
- **Why a document failed** - when the search model is the problem, a document says so and how to fix it: the key was
  refused, there's no credit left, the limit is reached, the provider can't be reached, or the model isn't there. It's
  called damaged only when the file itself can't be read. Memory search and Rebuild give the same reasons. (#1534)
- **A document search that can't run says so** - when the search model fails, or your documents need a new index,
  Row-Bot says why and how to fix it instead of "No results found". (#1539)
- **The search model, in plain sight** - while the search model isn't downloaded or doesn't load, Settings › Documents
  shows Download, or Retry and Repair, with its search settings instead of under Advanced. While it downloads you see
  only the progress. (#1534)
- **Process right after a start** - the first Process no longer fails with "Document settings couldn't be read".
  (#1534)
- **Dates in the morning brief** - a birthday, deadline or renewal date you mention in a chat now reaches the morning
  brief's dates. (#1428)

### Getting Started And Local Models

- **Download leads when nothing is running** - with no model server on this computer, setup opens on Row-Bot's own
  download, with the model that fits. It says how long the download takes and offers a quicker start with a smaller
  model. Ollama, LM Studio, vLLM and your own llama.cpp server wait under "Other ways to run models". (#1436, #1432,
  #1598)
- **"Waiting for the model…"** - a local model's first answer can take a minute. The chat now says it's waiting for
  the model instead of "Thinking…". (#1433)
- **A window that can only look says so** - setup says up front when the window can't download or sign in, and how to
  open one that can. (#1431)
- **Docker finds your models** - in the Docker image, setup finds Ollama and LM Studio on the computer that runs
  Docker, and Use connects them. (#1430)
- **Local models in Settings** - + in Settings › Models › Local offers only ways that aren't set up yet, and Row-Bot's
  download has Add a model on its card. (#1483)

### Chats, Tools And Answers

- **Row-Bot coordinates several chats** - ask for it ("Coordinate this: three chats, each writes a section") and Row-Bot
  plans the pieces, starts a chat for each, checks what comes back and reports to you. Results come back by themselves,
  and so does a line saying why when a chat fails or is stopped. A busy chat reads a new message at its next step. It
  starts chats only when you ask for that. (#1584)
- **Chats, beside the chat** - the details beside a chat list the chats it runs: what each is doing now, what it waits
  for and the last thing it said, with Stop beside each that is still going. (#1584)
- **Closing Row-Bot isn't your Stop** - a goal at work when Row-Bot closes is no longer marked as stopped by you, so it
  goes on after an update as it should. (#1584)
- **Row-Bot can use a sandbox for you** - ask it to do something in a sandbox, and it clicks, types and approves there
  itself. It asks you once per sandbox and chat, naming what the sandbox is connected to. After your yes there are no
  more cards for that sandbox, so commands it approves there run on this computer without asking. Real payments still
  ask you. Say no and each request comes to you, as before. To take a yes back, choose **Stop Row-Bot using it** in
  the sandbox's menu. What you say no to isn't asked again until you write in the chat. (#1583)
- **Simpler approval cards** - Deny and Approve stand alone, with Details beside them. Every other choice, such as
  "Allow in this chat", is under More with a line that says what it does, and the card names the risk only when it's
  high. (#1598)
- **Return on phones** - in every message box, Home's too, the phone keyboard's Return key adds a new line and the Send
  button sends. Phones with a stylus, and Home's box on any phone, still showed Send.
- **Skills out of the way** - Row-Bot finds the right skill by itself, so the message box no longer suggests skills or
  shows the ones in use. **+ › Skills…** and `/` still have them all: turn one on there to use it in every reply of the
  chat. The list is simpler too, with the ones that are on first.
- **Send feels instant** - a sent message leaves the composer at once with its bubble. Only a slow send says it's
  sending, and a failed send puts your text back. (#1434)
- **Changing a few lines of a file** - Row-Bot now edits part of a text file in place. The rest of the file, its
  encoding and its line endings stay exactly as they were. If the text it means to change isn't there, or is there
  twice, nothing changes. (#1496)
- **A long file is never cut by mistake** - a write that would drop most of a long file stops and leaves it alone, and
  replacing a file says how many lines it had and has now. Before, Row-Bot could replace a 2,000-line file with its
  first 25 lines and say it was saved. Code folders get the same stop. (#1496)
- **Connect a provider by asking** - asking Row-Bot to connect a provider you haven't set up shows the Connect card.
  (#1447)
- **Questions you can answer** - a question card's choices no longer ask you to type something in them. (#1448)
- **Memory first** - before asking about you (where you live, say), Row-Bot looks in what it remembers. (#1484)
- **Files back to the chat they came from** - from Telegram, Discord, Slack or WhatsApp, "send me the file" sends it
  back to that chat. (#1474)
- **Workflow notices say the result** - a workflow run's notice is its result, not a line about updating its notes.
  (#1429)
- **Fewer stuck tool loops** - a tool name the model makes up runs nothing, and the reply names the nearest real tool.
  A repeated search says to call what it found, and a search loop ends the turn. (#1471, #1479)
- **Rate limits read right** - a "too long" refusal whose token count contains 429 is no longer shown as a rate limit.
  (#1488)
- **Rapid-MLX** - Qwen models on Rapid-MLX get the sampling that matches whether they think. (#1476)
- **Models two providers list** - asking for a model two providers list now names both, instead of saying it isn't
  starred. (#1446)

### Fixes

- **Computer use on a Claude API key caches the chat again** - each step with a picture of the window sent the whole
  chat at full price; it is cached again, so each step costs less and starts sooner. (#1647)
- **Apps you switched off stay off** - a chat that another chat starts now keeps the apps you switched off in the first
  one, as helper agents already did.
- **No more freezes** - on Windows, writing its own memory use to the log once a minute could stop the whole app for
  seconds, at worst nearly a minute. (#1601)
- **Answers appear as they're written** - with models run on this computer by Row-Bot, LM Studio, vLLM and other
  OpenAI-compatible servers, and some API-key providers, the whole answer appeared only once it was finished. What a
  model says before it uses a tool now shows too; it was lost. (#1602)
- **Long chats on a ChatGPT plan** - each reply kept a list of what every earlier item used, which nothing reads. A long
  chat saved it again at every step; without it, one fell from 56 MB to 12 MB and saves and opens several times
  faster. Older chats shrink the next time you use them. (#1601)
- **A video that arrives moves nothing** - in the Video panel the player and its buttons keep their place from the
  start. Before, the cards under it jumped as it loaded, and a click could miss. (#1608, #1612)
- **Videos and sound start at once** - a video plays while it loads, and moving in it reads only the part you go to.
  Before, all of it was read first: 4 to 5 seconds for one of 96 MB. (#1603)
- **Pictures and long file lists** - small previews are made once and kept with the file, and deleted with it. A chat with
  thousands of files lists them at once after a start. (#1603)
- **Long chats stay quick** - typing, watching an answer being written and scrolling up no longer slow down as a chat
  grows. Older messages come in about half the time, and Home opens with fewer requests. (#1604)
- **A chat opens at its end** - one whose latest messages are very long could open some messages above its newest one.
  (#1604)
- **Long chats open sooner** - the newest messages show first and the earlier ones fill in above them, with what you're
  reading kept in place. (#1606)
- **Chats with many pictures scroll up smoothly** - a chat shows each picture by a lighter copy, and keeps a picture's
  or video's place while it loads, so what you're reading no longer jumps. Opening a picture or its Download button
  gives the original. In a browser, right-clicking one in the chat to save or copy it gives the lighter copy. A photo
  you attached keeps its place too as it appears. (#1605, #1607, #1610)
- **A chat you come back to is where you left it** - opening the chat you were reading from its name in the side list,
  on Home or in Search now brings you back to the same message, as the browser's Back already did, without counting
  its messages as new. Another chat still opens at its newest message. (#1610)
- **Memory search and Activity recover** - if the computer was too busy to start one of Row-Bot's helpers, memory search
  on this computer could wait forever and Activity stopped recording until a restart. Now the next use starts it again.
  (#1609)
- **Probe checks the model you use** - on a server of your own with several models, Probe in Settings › Models checked
  only the first one it listed, so the model you chose kept saying the server hadn't been checked. Now it checks the
  models you use. (#1611)
- **/skills opens the Skills list** - typed in a chat, it flashed the list and closed it again. (#1600)
- **Enter while a file uploads** - the message no longer goes without the file. Row-Bot says it's still uploading and
  keeps what you typed. (#1600)
- **CSV, Excel and JSON tables** - every row is counted and shown as it is in the file. Before, a row with a comma too
  many was left out without a word, 00123 became 123, and rows far down an Excel sheet couldn't be read. (#1563)
- **Saving on Windows** - a setting, note, chat or plugin no longer fails to save because another program, often the
  virus scanner, holds its file for a moment. Row-Bot waits up to half a second and tries again. (#1566)
- **A data folder behind a link** - if you moved Row-Bot's data folder to another drive and left a link in its place,
  every tool stayed off. Row-Bot now uses the folder the link leads to. (#1568)
- **Commands and Row-Bot's private folder** - a command that reaches it by a pattern now asks too. (#1568)
- **Documents after a restart** - finished documents stay Completed. Each start of Row-Bot marked those added in the app
  as failed, though search still found them. Documents marked that way are put right by themselves. (#1572)
- **Removing a cancelled or failed document** - it leaves the list at once. Row-Bot said it couldn't confirm the removal,
  though it had worked. (#1572)
- **The morning brief after a late night** - open Row-Bot between midnight and 01:30 and that day's brief still comes,
  once your quiet hours are over. It used to be made in the night and ran out before it could show. (#1570)
- **A file that was meant to be deleted** - after a reply that says a file was made and then deleted, or that a sandbox
  made it, Row-Bot no longer takes an extra turn to look for it. (#1570)
- **Whisper beside a cloud search model** - on a Mac, Row-Bot could close when you used Whisper and searched your
  memories or documents with a cloud search model. It no longer does. Nothing is indexed again. (#1533)
- **Search on a rented Windows computer** - some Windows computers in the cloud report a processor feature they can't
  use, and Row-Bot closed there as the Qwen3 search model started. It no longer does, and nothing is indexed again.
- **A package that can't be read** - one with a damaged `plugin.json` no longer hides every other package in Apps. It's
  listed, says what is wrong, and can be removed there. Home names it once. If a list can't be read, Apps says so.
  (#1573)
- **Updating while a chat waits for you** - on a Claude plan, a chat that waited for an approval kept a helper running
  after you quit Row-Bot, so the Windows installer stopped and Row-Bot didn't open again. The helper now ends with
  Row-Bot, and an installer that has to stop leaves your Row-Bot as it was. (#1573)
- **Deleting a memory** - the question before Row-Bot deletes a memory now says which memory it is. It only gave a number.
  (#1573)
- **Buddy after a restart** - Buddy no longer turns into Row-Bot's logo when Row-Bot restarts under an open page. (#1573)
- **Finished chats that looked busy** - A chat that started agents and then waited for your answer no longer keeps
  saying "Preparing agent work" after it has finished. (#1574)
- **No more standing still on Windows** - Row-Bot could stop answering for seconds just after it started, or the first
  time you dictated, while memory search or the speech model loaded on a busy computer. (#1575)
- **Agents that finish later** - When an agent finished after Row-Bot's reply, the chat showed Row-Bot's internal note
  about it inside the next answer. It no longer does, in chats where it already happened too. (#1576)
- **Answers after an agent finished** - the open chat now shows them as they come. Before, they only appeared after a
  reload. (#1577)
- **Writing while an agent works** - your message is no longer shown twice, or marked as interrupted although Row-Bot
  answered it. (#1577)
- **Search everything (Ctrl+K)** - it now finds messages in older chats too. It read only the newest ones and then said
  there were no results. (#1586)
- **A model server that's off** - the chat says it couldn't reach the server and to start it, instead of showing
  Windows' own error text. (#1586)
- **Grok** - when your Grok plan's allowance is used up, Row-Bot now says so and links to where you see when it resets,
  in chats, for pictures and video, and in the runtime test. It used to say the account wasn't authorized. (#1581)
- **Writing while a goal works** - when your message starts an agent, the goal's next step waits for that agent. It ran
  beside it, which used up one of the goal's turns. (#1587)
- **Goals with agents** - a goal whose agents finished after the reply did every step twice at once, which used up its
  turns and paid models twice as fast. It now takes one step at a time, and you see each one in the chat. (#1579)
- **A no stays a no** - when you decline an action while an agent is still at work, Row-Bot now only tells you what the
  agent found when it ends, and doesn't take the work up again. (#1580)
- **Memory search** - without its search model, the notice now says to download it, instead of promising that it catches
  up by itself. (#1576)
- **Needs you** - an app package that won't load no longer empties Needs you on Home. It's listed there, beside
  everything else that needs you, and the update notice shows again. (#1497)
- **GitHub** - a new Row-Bot lists GitHub as an app to connect, not as Ready, until you sign in. Public repositories
  still work without an account. (#1497)
- **Updated to** - after you install a newer version yourself, Settings › Updates no longer says it was updated to the
  older one. (#1497)
- **An open Updates page** - it follows an update that downloads in the background, and it no longer stays on loading
  bars after the restart. A page that can't read Row-Bot's newer answer reloads itself. (#1508)
- **Going back to an older version** - Settings › Updates offers it only while that version is on your computer, and
  says so if going back didn't work. (#1569)
- **Going back a version** - Settings › Updates says which version you're back on, and that the newer one is still
  here to switch to. (#1508)
- **Setup without Ollama** - the row for models on this computer names the model Row-Bot can download, instead of
  "Ollama isn't installed yet". Home's "Choose how Row-Bot thinks" follows a model download while it runs. (#1508)
- **Model servers already running** - + in Settings › Models › Local says LM Studio, vLLM or llama.cpp is running and
  connects it. Settings and setup count the same Ollama models. (#1508)
- **One name for Talk's listener** - Settings › Voice names the speech model Talk really uses, not always Whisper.
  (#1508)
- **Row-Bot on a server** - local models and Learning say where Row-Bot runs, not "this computer", and a container
  with no camera no longer offers Camera 1. (#1508)
- **Collapsed sidebar** - no sideways scrollbar under Buddy on Windows. (#1508)
- **Long messages in Settings** - when an install or a check fails, the message gets its own line, and the text beside
  the button stays readable. (#1534)
- **Installs in Settings** - while a voice, Cua Driver or Row-Bot's browser installs, its button says what it's
  doing instead of "Checking…". (#1505)
- **Buddy's Stop button** - the red Stop on Buddy's pill has the same shape as the buttons beside it. (#1501)
- **Buttons with a colon in their name** - Row-Bot's browser can now click them, such as "Approvals: Ask". (#1583)
- **Downloads and menus on websites** - a download or a dropdown that would delete, buy or send something now asks you
  first, as any click does. (#1583)
- **Embedded parts of a website** - in Row-Bot's browser, a payment form, map, video or sign-in box from another site
  shows at its right size. It could be laid out up to twice as wide, with part of it cut off. Designs open in a sandbox
  take clicks there too. (#1585)
- **A sandbox's approvals and questions** - Approve, Deny or a choice in your main chat reaches the sandbox the first
  time; the same card no longer comes back. The card now says what you approve: the file, the command or the address. A
  request that changed while its card was up is asked again, and the card says so. (#1503)
- **Approvals for several actions** - when Row-Bot asks for several actions at once, the card lists every one of them,
  not only the first. A card with a long text shows how it starts and says there's more; Details has the rest. A card
  with very long or very many actions no longer ends the reply. (#1503)
- **Paying on a website** (Payments, preview) - your answer to the payment card counts the first time, and the shop's
  button is pressed once. (#1503)
- **Chats that message each other** - Deny on "Keep going?" now stops the message, and a chat that waited for your
  answer still sends its reply back. (#1503)
- **Links with brackets** - a link whose address has brackets, as many Wikipedia pages do, opens the right page and no
  longer leaves a stray bracket, in chats, cards and guides, spoken answers, and messages sent to Slack and Telegram.
  (#1500, #1507)
- **Long chats** - steps from earlier replies no longer show again under every new one, and the start of a long open
  chat is still there when you scroll back. (#1507)
- **"Check message"** - no longer flashes by on every send. Only when a send couldn't be confirmed, the chat offers
  Check if it was sent. (#1507)
- **Buddy after a reply** - Buddy's line in the sidebar catches up as soon as a reply ends. It could say it was still
  working for a while longer. (#1507)
- **Claude plan** - Home says Claude signed you out only after you used Claude in Row-Bot. (#1468)
- **Subscriptions** - a sign-in that connects in the dialog says Connected. (#1467)
- **Updates on a Mac** - a Mac whose menu-bar app is older than 5.5.1 is offered the full installer. (#1458)
- **Windows PowerShell** - the version Row-Bot reports comes from PowerShell itself, not an out-of-date registry
  entry. (#1461)
- **Pages that reload** - a page closing a sheet as it reloads no longer hangs. (#1482)
- **Opening a chat on a busy computer** - a chat no longer opens empty with "Connection interrupted" while Row-Bot is
  slow to finish saving something else. (#1526)
- **A message that couldn't be saved** - when Row-Bot can't save what you send, it now says nothing was sent and you can
  send it again. Before, the chat could stay stuck on "Check if it was sent" and take no more messages. (#1529)
- **After a change that was cut short** - when Row-Bot closed during an install or a settings change, it could refuse
  every later change to that setting, even after a restart. Now the next one just works, and Row-Bot says what to
  check first. Settings already stuck this way work again too. (#1535)
- **Checking a message** - "Check if it was sent" is in the notice above the message box, on a phone too. It was hidden in a
  menu there. If a check can't tell, Stop checking is beside it, so the chat can always send again. (#1531)
- **Reloading while you talk** - after a reload, voice could say it was busy for up to 6 minutes. Now the new page can
  start it again at once, and a Live voice session that's cut off always ends its connection to the provider. (#1526)
- **Gemini Live that stopped early** - it stopped after 2 minutes of sharing or on mute, or when one picture of what you
  share was refused. Now it goes on. (#1541)
- **Live voice for as long as you talk** - no more ten-minute limit: it stops after five minutes when nobody talks,
  because it's paid by the minute, and the voice bar says so a minute before. (#1541)
- **Row-Bot Voice** - "The speech service didn't answer" goes away once the service answers again. (#1541)
- **OpenAI Realtime** - Live voice says Listening only once it is connected, so your first words aren't lost.
  (#1516)
- **Dictate without ffmpeg** - Dictate and narrating in Show Row-Bot how work on a computer without ffmpeg; before,
  Dictate recorded, then said the audio decoder wasn't available. (#1532)
- **What Talk still needs** - without its voice (Kokoro), Talk says so and opens the set-up, where it said voice
  stopped working. The message goes at your next press, so it no longer covers Dictate. (#1532)
- **The chat you picked stays open** - renaming or pinning a chat and quickly opening another no longer brings the first
  one back. (#1520)
- **Adding up a list** - the calculator adds up a list of amounts in one go, and finds the largest or smallest, where it
  refused lists before. Given several steps at once, it used to answer only the first, a wrong number; now it says
  that nothing was calculated. (#1561)
- **Pictures nobody has looked at** - when Row-Bot can't look at pictures in a chat, opening an image file says that
  nobody has seen it, instead of telling Row-Bot to look. (#1561)
- **Quick chat switching** - going back and forth between chats stays fast for much longer. (#1520, #1559)
- **Outputs right away** - a picture or file Row-Bot just made shows in the chat's Outputs at once. It could take over
  ten seconds. (#1520)
- **The model list is quicker without internet** - after a start, Row-Bot asked models.dev again for every provider,
  and Ollama's models could take over two minutes to show. It now asks once for each refresh.
- **No false "Row-Bot is offline"** - on the computer Row-Bot runs on, losing the network no longer says that Row-Bot
  is offline. It isn't, and the chat carries on. A phone or another computer that loses its network says so once, not
  twice. (#1520)
- **Opened while it's off, Row-Bot comes by itself** - open Row-Bot's address, or its icon on a phone, while Row-Bot
  isn't running, and the page says so in plain words, in light or dark. Once Row-Bot is back, it opens what you wanted,
  with nothing to press. It used to be a bare page that stayed.
- **A page that can't load says so in its place** - open a page while this device is offline and the sidebar stays,
  with Try again on that page. It used to replace all of Row-Bot and tell you to restart it. A chat not loaded yet says
  it opens when Row-Bot reconnects, and no longer looks empty. (#1524)
- **Steps you opened stay open** - steps you open while Row-Bot works no longer close when the reply ends. (#1510)
- **Apps › Advanced** - the server list loads when an app you installed has saved settings. (#1510)
- **Home** - with For you on, Home says when it couldn't read your workflows or health checks. (#1510)
- **Document queue** - Retry and other queue actions work again when the disk is busy for a moment, and a locked queue
  or a full disk no longer makes Row-Bot set your queue aside as damaged. If the queue can't be read when Row-Bot
  starts, it keeps trying and carries on by itself; you no longer need to restart. (#1518)
- **Video exports** - asking for a publish kit twice in a row no longer makes the same video twice, and two exports that
  finish together are both kept. (#1518)
- **Files in the Developer panel** - the file list no longer says "Folder unavailable" because Row-Bot was writing files
  at that moment. (#1518)
- **Self-improvement store** - a read during a save sees the previous store, never an empty one. (#1460)
- **`row-bot --version`** - prints the version and exits. (#1485) It leaves nothing in your data folder, and asking it
  right after an update no longer counts as a failed start. On a Mac it no longer opens Row-Bot.
- **`row-bot` commands on a Mac** - `run`, `serve`, `access`, `plugins`, `--compact-chats`, `--restore-data` and
  `--help` work in Terminal as on Windows and Linux, instead of opening the app. (#1522)
- **Paths you type after `row-bot`** - `--output-dir out` or `--workspace sub` counts from the folder you're in. An
  installed Row-Bot counted from its own folder. `row-bot access --data-dir` is used, not ignored. (#1522)
- **A failed `row-bot run` right after an update** - is no longer run a second time, and no longer undoes the update.
- **A sandbox started by `row-bot run`** - stops when the run ends. It used to keep running, and nothing stopped it.
  (#1522)
- **Stopping Row-Bot while it starts or closes** - Ctrl+C then, or pressed twice, no longer leaves its server running
  on a Mac or Linux. (#1522)
- **MCP servers you add** - start in a folder of their own in your data folder unless you name one, not inside the
  installed Row-Bot. (#1522)
- **Downloads in Settings** - the search model, Whisper, Kokoro, SenseVoice and Cua Driver show how far they are, also when you leave
  Settings and come back. Cua Driver says its size before you install it, Whisper's sizes are the real ones, and a
  Whisper download that stopped halfway is no longer shown as installed. Python for your projects says its real size
  too (22 to 35 MB, not 70). (#1522)
- **Download logs stay in Row-Bot's folder** - what Hugging Face's library writes while it downloads a model is kept in
  Row-Bot's data folder, no longer in your home folder's `.cache`. Models you already have stay where they are. (#1528)
- **Very long approval cards** - a card with many long actions shows and takes your answer about three times faster.
  (#1527)
- **Workflows whose model isn't signed in** - the run ends at once and says which sign-in to renew, instead of trying
  for two and a half minutes. A run that will try again says when, in its chat and beside it. (#1518)
- **Skipped questions** - when you skip a question and Row-Bot goes on with its own pick, that pick is never saved to
  memory as yours. (#1518)
- **Account checks** - a check that couldn't reach GitHub, Google, Outlook or X, because you're offline for example, no
  longer warns about your account. (#1518)
- **A slow start says why** - when opening takes more than a few seconds, the page says so. On a Mac it says to answer
  macOS's question about your saved sign-ins, which can be behind the window. (#1518)
- **Posters** - ask for a poster in any chat and Row-Bot starts a design, also when it needs a picture. (#1518)
- **Sandboxes** - ask for a sandbox on a model on this computer by name, and it starts on that model with none of your
  sign-ins. (#1518)
- **Skill suggestions** - asking for a smaller circle in a drawing no longer offers the skill for making a page. (#1523)
  Workflows about IT and automation, such as a Microsoft 365 device inventory, are no longer mistaken for Row-Bot's own
  maintenance and dropped. (#1498)
- **A tool turned on in the middle of a task** - where the running task can't use it yet, as in `row-bot run` or a
  helper, Row-Bot says so and goes on without it instead of looking for it. (#1562)
- **A new design or code folder outside Row-Bot's own chats** - asked for in a chat app or with `row-bot run`, Row-Bot
  goes on working in it at once instead of stopping after making it. (#1562)
- **Showing a picture** - in chat apps and `row-bot run`, Row-Bot no longer tries to show a picture with a tool it
  doesn't have there. (#1562)
- **Links in bold** - a bold link in a reply shows its words, not asterisks. (#1518)
- **Telegram and WhatsApp settings** - "Reply to voice notes with a voice note" shows before the channel has loaded.
  (#1518)
- **Videos from pictures** - still pictures and screenshots in a video keep their own colours. Before, red could turn
  purple and white mint. (#1571)
- **Other shapes in the Video panel** - Make shows "Making" at once, also after a reload, and the finished video appears
  by itself. If it can't be made, its row says why. (#1571)
- **The sidebar in a narrow window** - in a window just over 1,024 pixels wide, its button opens it over the chat
  instead of doing nothing, and it's open again once the window is wide. (#1571)
- **Messages from other chats take one line** - "Received a message from" or "Received a reply from" and the chat's
  name. Open the line to read it all. A long task given to an agent folds the same way. (#1578)
- **Chats answer each other once** - a chat asked something by another chat no longer sends its answer twice. (#1578)
- **What you send while Row-Bot works** - once Row-Bot has read it, it's an ordinary message in the chat, with what
  Row-Bot does next below it. It used to stay above the message box until the reply ended. A follow-up to agents at
  work shows in the chat the same way. (#1582)
- **A file you send while Row-Bot works** - it waits and is read with its message. It used to stay behind in the
  message box, and nothing said so. (#1582)
- **A message right after Deny** - it goes like any other. Sent within a moment of answering a card, it was refused
  with "This approval expired". (#1588)
- **Words typed as a chat opens** - they stay. Typed in the moment you go back to a chat, they could disappear from the
  message box. (#1597)
- **The microphone after a quick End** - ending voice in the moment it starts now turns the microphone off. It could
  stay on until Row-Bot's window was closed or reloaded. (#1597)
- **Several windows at once** - Row-Bot no longer freezes with three windows or side-by-side tabs showing chats. Each
  window now holds one connection to Row-Bot instead of two. (#1592)
- **The browser in its own window** - approving a browser step works with the Browser pane popped out. Both windows
  froze before. (#1595)
- **Line endings on Windows** - saving over a file keeps its line endings. Files with Unix line endings were turned into
  Windows ones. (#1496)
- **Memory and document search** - faster on Windows, where each search also took about 250 MB of memory for a moment.
  Home › Monitor says how your memory index really is, and a memory saved while the index is rebuilt no longer marks it
  as failed. (#1533)
- **A smaller Row-Bot** - a library search no longer needs is gone. Once installed, Row-Bot takes 66 MB less on Windows,
  65 MB less on Linux and 17 MB less on a Mac. (#1533)
- **`row-bot run` with redirected output** - on Windows, a finished task no longer exits with an error when its answer
  has a character such as "→". The answer is printed as UTF-8. (#1496)
- **Charts** - charts are written with Python's own JSON: orjson has open advisories without a fixed release. (#1537)
- **WhatsApp** - the libraries behind the WhatsApp bridge are up to date. (#1536)
- **Workflow runs that end at once** - a run always lists what it posted or sent, and one that failed after that never
  tries again by itself. (#1590)
- **Start-up** - the server no longer keeps its launch key in its environment. (#1589)

### Downloads You Can Check

- The release files built by GitHub now carry build provenance attestations, so you can check that a download came
  from Row-Bot's release workflow: `gh attestation verify <file> -R siddsachar/row-bot`. The Windows installer is
  signed on its own and isn't attested. (#1486)

### Privacy

- Slack and Telegram tokens are checked once with Slack or Telegram when you save them, and Outlook signs in with
  Microsoft directly. Nothing goes through a Row-Bot server.
- The install count is unchanged: it works as documented on the privacy page and can be turned off in Settings ›
  System › Privacy.

### For Hosts

- **No breaking changes or new host settings.** Existing setups, data volumes, ports and environment variables work as
  before.
- **Docker Compose:** `deploy/docker/compose.yaml` adds `extra_hosts: host.docker.internal:host-gateway`, so a
  self-hosted container can reach model servers on the computer that runs Docker. In the official image, Ollama's
  default address is now `host.docker.internal:11434`, and `OLLAMA_HOST` still wins when set. On a known host's pod
  (PikaPods, Railway) none of this applies, and Row-Bot never looks at the computer around the container.

---

## v5.5.1 - Settings From Your Chat, Calmer Reconnects, And Fixes From Real Use

Row-Bot 5.5.1 fixes what people found using 5.5. Ask in a chat and Row-Bot changes a setting for you: the look,
voice, the model, the window, updates and logs. It sets up voice, its browser and computer use with you, step by step,
and anything it downloads waits for your OK. Settings reads more simply: cards, short choices, and no dead ends.

A Row-Bot that stops answering now shows a calm "Reconnecting…" notice instead of an alarm. Something that changes the
moment a window opens shows straight away. A published Designer deck can no longer script the Row-Bot window that opens
it. 5.5.1 arrives through background updates.

### Security

- **Published Designer decks now run sandboxed** - a published deck runs in its own isolated origin, so it can no
  longer reach a Row-Bot window that opens it. Decks look and work as before. (#1398)
- **The window's sign-in stays private** - the app window's one-time sign-in is handed over privately, so another
  account on the computer can't read it from the list of running programs. (#1340)

### Settings From Your Chat

- **Change a setting by asking** - Row-Bot can change the look (every open window follows at once), voice, window,
  update channel and log choices, and pause Learning. It can make a chat stricter or set how hard it thinks.
- **Set things up together** - Row-Bot can set up voice, its browser and the search model on your OK. It can download a
  model to run on this computer, or Talk's speech model, when you say yes.
- **Connect what's missing** - asking for a provider you haven't connected shows a Connect card. "Connect Slack" offers
  the Slack channel, for talking to Row-Bot from Slack, beside Slack's app.
- **Any model you name** - Row-Bot can switch to a model you haven't starred yet, and stars it for you.
- **Computer use, step by step** - asking Row-Bot to use your computer before it's set up shows a Set up computer use
  card with the same three steps as Settings. Only you can press them.

### Settings, Simpler

- **Cards and short choices** - Appearance, Tools, Storage, Devices, Data, Chat apps and Memory use card rows. Short
  choices are segments, and colours are swatches.
- **No dead ends** - Settings pages that left you with nothing to press now offer the next step. Settings search finds
  where the approval level is chosen.
- **Approval level** - Settings › System now says a new chat starts at the level you last chose, Auto until you
  choose one. (#1451)
- **Things where you'd look** - the Dream Cycle is in Memory, "Create skills while chatting" in Skills, and "Check
  connections every hour" in Privacy. Importing from another assistant has one place, and sandboxes are one row on Data.
- **Quicker set-up** - connect a chat app in one click. Payments turns on in one step, asking for your limit as you turn
  it on. Computer use sets up in three numbered steps. Voice has one Set up voice card and one Speech models list.
- **Clearer pages** - Memory settings say "your memories". Monitor's logs open on Problems. The Proactive log shows one
  line per run of checks, each check on expand. Learning shows its training details only once training is on. The
  Talk menu gives each Live voice one short line, and the Morning brief and End-of-day wrap say what they do.

### Chats And Answers

- **Calm when Row-Bot isn't answering** - a chat opened while Row-Bot is down, or one that keeps loading, shows the
  calm "Reconnecting…" notice with Try now, not the red disconnected banner. (#1347)
- **Nothing missed as a window opens** - something that changed in the first moments after a window opened (a new
  watch, an approval, a run finishing) could stay hidden until it changed again; it now shows straight away. (#1423)
- **Send is ready sooner** - after a reply ends, Send is ready as soon as Row-Bot has your message, not after the
  sidebar's list reloads.
- **Approve while a run ends** - an approval you answer while the run that asked is still finishing goes on once it
  ends, instead of saying Row-Bot is still working. A spoken yes is no longer dropped.
- **Buttons wait instead of refusing** - a card or reply button pressed while Row-Bot answers waits for the answer to
  end, instead of showing a notice that stayed.
- **Clicks open at once** - a guide, sheet or panel you open no longer waits behind Row-Bot's background reads.
- **Helpers stop showing as working** - helpers whose parent turn ended without an answer are settled, so the chat and
  Buddy no longer show them working until the next restart. Thanks to @mvanhorn. (#1407)
- **Workspace skills are followed** - a short skill in your workspace is followed when it applies, not just seen.
- **Questions you can answer** - a question card no longer offers a choice that asks you to type; Other… does that.
- **Composer** - Markdown formats as you type, a phone's Return adds a new line, and every control in the phone's
  composer works by touch. A chat's first-words name drops list marks. On a touch screen, Talk says why it can't start.

### Interfaces And Shopping

- **Tables** - a wide table keeps its first column in view when it scrolls sideways, and Compare keeps its row names
  in view.
- **Charts** - two series read apart in both themes, each chart has one name, and tables keep their currency signs.
- **Breakdowns** - each amount reads from its place, sliders rest on the exact amounts, and the total says how far it
  moved.
- **Product photos** - photos are at most 1,600 px, so a whole gallery shows on a phone. A photo still loading keeps
  its place, and a product with no photo in its data uses the picture the page shares.
- **Gallery photos hold still** - a photo keeps its square until it's drawn, so the arrows don't jump on a phone, and
  going back to a photo shows it at once. A photo that can't be read shows as missing. (#1449)

### Chat Apps

- **No tool log before a question** - a turn that stops to ask you posts no list of the tools it used, and words
  before and after a tool stay apart. (Telegram, Slack and Discord.)
- **Screenshots are found** - a screenshot taken in a chat app's turn is kept in that chat's files and found by its
  name.
- **Slack replies arrive** - fixed: a reply Slack streamed in a thread could stop at "I…" and never finish. If Slack
  refuses a streamed reply, Row-Bot posts it as a message instead. (#1452)

### Computer Use

- **Keeps off its own Row-Bot** - computer use never acts on the Row-Bot it runs in, at any approval level. Any other
  Row-Bot, such as a sandbox or demo copy, is an ordinary app.
- **Your files, not a search** - Row-Bot doesn't search your whole user folder from a terminal. What it made is in
  Outputs.
- **Save dialogs** - a Save dialog is told to type the path, and a step after a pause for your mouse says so.

### Models And Providers

- **A model you just downloaded can chat** - fixed: a model you just downloaded with Row-Bot could refuse to chat until
  you checked it by hand in Settings › Models; Row-Bot now waits for it to load. (#1425)
- **Rapid-MLX** - Rapid-MLX is a Server type for custom endpoints: choose it for a Rapid-MLX server on an Apple Silicon
  Mac, from Row-Bot on any computer. Images reach vision models, and Qwen models get their recommended sampling
  settings. Thanks to @raullenchai. (#1412, closes #1046)
- **Too long, behind a router** - a request a provider refuses as too long, when a router reports it only as "Provider
  returned error", is recovered like any other too-long request.
- **Reasoning kept** - a note or page picture at the end of a request no longer drops the turn's reasoning on custom
  endpoints.
- **Models in Settings** - Models shows Ollama once, adds models from one place, and lists keys as first run does.

### Designer, Documents And Voice

- **PDF previews in Safari** - each preview now loads from its own address, so Safari shows it. (#1397)
- **Fonts aren't "missing pictures"** - a web font link for a family Row-Bot has offline no longer warns that pictures
  couldn't be included.
- **Documents free their space** - removing a document also deletes the copy of its source that processing kept.
  (#1339)
- **Voice in Firefox** - closing the voice no longer leaves a stray error. (#1399)
- **A spoken yes to a tap-only card** - Talk now says the card needs a tap on the screen, instead of saying nothing.
  (#1454)

### Desktop And Sandboxes

- **Sandboxes on Windows** - fixed: on Windows, a sandbox's status change could be lost if Row-Bot read it at the same
  moment, so it could look stuck while starting. (#1437)
- **Mac menu bar** - Open in Browser opens a signed-in tab, and `row-bot --quit` quits Row-Bot. (#1344)
- **`--no-open`** - starts Row-Bot in the tray only. (#1338)
- **Profiles** - tray tooltips name the profile, and Row-Bot never takes over a port another profile is using. (#1341)
- On a Mac that updated to 5.5.1 in the background, the menu bar's Open Row-Bot, Open in Browser and Buddy items, and
  the Dock icon once the window is closed, may do nothing. Choose Quit in the menu bar and open Row-Bot again to bring
  it back. Installing 5.5.1 from the DMG fixes this for good.

### For Hosts

- **No breaking changes or new dependencies.** Existing setups, data volumes, ports and environment variables work as
  before.
- **Published decks:** files under `/published/` are now served with a sandboxing Content-Security-Policy, so a deck's
  scripts run in an opaque origin.

---

## v5.5.0 - Answers You Can Use, Computer Use That Keeps Going, And Room To Breathe

Row-Bot 5.5 answers with something you can use. A reply can draw a small interface right in the chat: a chart, a
table, a timeline, a form, or cards for the products it found, with their photos, prices and a comparison. Pages are
made only when you ask for one.

Computer use no longer stops when you touch the mouse. It waits while you work and carries on when you stop. Anything
that moves money now always asks you, whatever your approval level.

Everything Row-Bot downloads lives in one folder you can move. Settings › Storage shows what Row-Bot keeps and frees
space with one tap, and Row-Bot tidies its own leftovers. Sandboxes start with your preferences and can be opened from
the thing you want to try. A lost connection reconnects by itself.

Payments arrive as a preview, off unless you turn it on. 5.5 arrives through background updates.

### Interfaces In The Chat

- **Answers you can use** - when the answer is numbers, a plan, a comparison or a set of choices, Row-Bot draws it in
  the reply with its own controls: charts, tables, metrics, timelines, inputs and buttons. Open one bigger, or pin it
  to Home. Nothing in it loads from the internet.
- **In your chat apps too** - Telegram, Slack and Discord get an interface's buttons, and a press answers the chat.
- **Pages when you ask** - Row-Bot makes a page only when you ask for one. To keep an interface as a page, tap the
  page icon on it once.
- **Drawn, never raw** - an interface a model writes without its usual wrapper is still drawn, never shown to you as
  code. Cards it forgets to place still appear.

### Shopping

- **Product cards** - when Row-Bot reads a shop's product page, it takes the name, price, availability, rating and
  photos from the page's own data. A was-price appears only when the shop marks one. Ask for products and you get
  cards, a side-by-side comparison of up to four, and a short pick.
- **Photos stay in the chat** - product photos come through Row-Bot and are kept only with that chat. Deleting the
  chat deletes them, and a forked chat keeps them. Your chat apps get the photos as an album.
- **Shopping that fits you** - Row-Bot uses what it knows of your size and taste. If it doesn't know, it asks you one
  question rather than guessing. It does a search or two and reads the best pages, skipping any shop that refuses.
- **Show me pictures** - asking for pictures redraws the products' cards, with every photo. Nothing is downloaded.
- **Stop means stop** - "stop it" ends a helper Row-Bot sent off to research, in one step.

### Computer Use Keeps Going

- **You can use your computer too** - move the mouse or type while Row-Bot works and it pauses, showing "Paused while
  you use the computer". About two seconds after you stop, it takes a fresh look and carries on by itself. There's no
  "Carry on?" to answer. Only Esc or Stop end it.
- **Steps it asks you for** - when Row-Bot asks you to sign in, enter a code or allow a permission, your typing is
  expected and doesn't pause it.
- **Check setup works** - Check setup for computer use no longer always fails, and says so when it couldn't check.

### Safer By Default

- **Money always asks** - paying, a booking that charges, a pay button on a website or on screen, and an app's money
  tools always ask you first. That holds on Ask, Auto and Hands-off. The only exception is an allowance you set by hand
  in the Payments preview; no rule Row-Bot suggests or saves can cover them. The card says "Only you can approve
  payments."
- **Approved in Row-Bot only** - a payment is approved only in the Row-Bot app, never from a chat app. A payment card
  in Telegram, Slack or Discord says it waits in the app.
- **Auto reads the whole script** - on Auto, the reviewer reads the whole script a command runs, not just the
  command. That covers `python tidy.py`, an `npm run` or `pnpm`/`yarn`/`bun` script, or a Makefile. Anything too long
  or unreadable to review comes to you.
- **Your workspace stays put** - Row-Bot's file tools never delete or move the workspace folder itself, whatever
  the approval level. It deletes or moves the files you mean by name.

### Storage

- **One place for downloads** - every model and runtime Row-Bot downloads lives in one folder, and you can move it in
  **Settings › Storage**. Sandboxes use the same copy, so nothing downloads twice.
- **Space checked first** - every big download, install, update, backup or render checks for room first. If there
  isn't enough, it says so plainly, for example "Needs 9.4 GB, 3.1 GB free on C:".
- **See what Row-Bot keeps** - Settings › Storage lists chats and files, Learning, sandboxes, videos, backups, and logs
  and caches, each with its size. **Free up** shows what goes before it deletes anything.
- **Tidier by itself** - when idle, Row-Bot deletes its own leftovers that are over 30 days old: crash reports,
  restore copies and unfinished temporary files. It always keeps the newest 3 of each, and never touches your files or
  your backups (**Free up** clears old backups when you choose). A sandbox unused for 30 days is removed after a week's
  notice, and databases give back unused space.
- **Space comes back** - deleting a plugin frees its space, deleting a document frees its search index, and each
  attached file is kept once in its chat.
- **Voice models** - each voice model can be removed in Settings › Voice.
- **Uninstalling on Windows** - the uninstaller says what stays on your computer.

### Sandboxes

- **Try it from where it lives** - **Try in a sandbox…** sits on your workflows, skills, MCP servers and agents. New
  chat ▾ lists your running sandboxes.
- **Starts like you** - a new sandbox starts with your appearance, voice and model choices. It never copies your keys,
  chats or memory, and it starts empty.
- **Its own models** - a new sandbox's model menu lists the models on this computer, and those of the sign-ins you
  gave it.
- **Lends nothing unless you say** - on a new sandbox, every sign-in switch (your Claude plan, ChatGPT, Grok and each
  API key) starts off. Switch on what it may use. Models on this computer work without any.
- **Steadier** - a sandbox keeps its address, so tabs and bookmarks still work. Saving while a chat in it is working
  asks first, and deleting a sandbox removes the keys it saved.
- **More on its row** - the row's More menu has **Bring items in**, **Use an item in your Row-Bot** and **Copy
  diagnostics**.
- **Knows it's a sandbox** - Row-Bot inside a sandbox knows that its files and outbox are made up, and that the
  sign-ins you lent it are yours to use there.

### Chats, Runs And Answers

- **Checks before "done"** - Row-Bot checks a result against what you asked before it says a job is done. It takes
  the least destructive way to do it, unless you ask otherwise.
- **No silent stops** - Row-Bot no longer stops after saying "Let me …", or after an empty reply following a tool
  result.
- **Workspace skills** - Row-Bot now sees skills kept in a workspace's `skills/` folder and can open the one that fits the work.
- **Long attachments** - when an attached document is too long to send whole, the cut ends on a page or line. It
  says what's missing and how to read the rest.
- **Reconnects by itself** - a chat that loses its connection keeps trying again, every 30 seconds at most, and never
  gives up. A notice offers **Try now**.
- **Faster long replies** - long streamed replies draw much faster.
- **Stop stops everything** - Stop on a chat also stops the helpers its turn started, including their browsing.
- **Search** - a chat found by its title is listed once.
- **Keys stay out** - a key kept out of your message shows as a quiet chip where it was. Pasted keys stay out of
  chat-app messages and voice.
- **Workflows** - workflows no longer fail with "database is locked" just after their store is created.
- **Python for your projects** - the first time a command needs Python on a computer without it, Row-Bot asks once
  to install it (about 70 MB). Then it runs the command.
- **Guidance** - Row-Bot finishes what it said it would start, never suggests turning off a security setting to get
  work done, and, when a saved preference comes up that a request goes against, asks one question first.
- **Workflow channels** - a workflow set to deliver to a channel that isn't set up is told which channels are.
- **Very long chats** - very large context windows summarise older turns at about 400K tokens, so a long chat no
  longer sends hundreds of thousands of tokens on every turn. Local models through Ollama leave room for their reply.
- **`row-bot run`** - `row-bot run` no longer offers to present results it has nowhere to show. A command's wait
  ends a minute before the run's `--timeout`, and the command carries on in the background. A run stopped by SIGTERM
  still writes its trajectory, answer and summary. A run that ends on work it promised for later no longer reports
  "done". A custom endpoint that states no context window logs that Row-Bot assumes 32,768 tokens, and how to set the
  real one. A run is told never to fetch a published benchmark or coding exercise's tests or reference solution;
  docs, libraries and the tests in its workspace are fine.

### Video

- **Music and shots** - the storyboard's Music row lets you choose the music, including your own track. Each scene
  takes a shot: wide, medium, close, pan or push in.
- **Versions** - a project keeps the videos of its 3 newest versions.
- **Plays anywhere** - generated videos play in the browser even without H.264.

### Providers

- **OpenCode** - OpenCode works with its own routes and keys and is named **OpenCode Console**. One OpenCode key
  serves Console and Go. Free models, which OpenCode serves only to its own app, are no longer listed.
- **Clearer checks** - a refused key says why and where to check it. A slow or timed-out model check ends and says
  so, instead of holding up Row-Bot's own models.
- **Downloads** - a model download that slows to a crawl continues on a new connection.
- **LiteLLM** - the docs show how to use LiteLLM through a custom endpoint.
- **MiniMax-M4** - MiniMax-M4 is recognised as a model that sees images and video, so it can be picked for vision.
  Thanks to @octo-patch.
- **ChatGPT sign-in** - a ChatGPT sign-in finishes even if the page that started it is closed.

### Voice

- **Your first words** - a cold Talk start keeps what you said straight after pressing Talk.
- **Set-up first** - Talk before a speech model is set up says so, with a button to Voice settings.
- **Hidden mic prompt** - if the microphone hasn't opened after a second, Talk says to allow it in the prompt, then
  starts as soon as you do.
- **Prices** - Live voice prices in the Talk menu say when they were checked.
- **Quit on Windows** - `row-bot --quit` (or `Row-Bot.exe --quit`) quits Row-Bot without the tray, and a normal
  `taskkill` or sign-out closes it cleanly.
- **Open in Browser** - the tray's Open in Browser opens the running Row-Bot and never restarts it.

### Payments (Preview)

Payments is off for everyone. It needs `ROW_BOT_PAYMENTS_PREVIEW=1` and then your own switch in Settings › Payments.

- **You hold the money** - Row-Bot holds no money and no card numbers. You set a monthly limit and allowances for shops
  it may pay without asking. Anything outside an allowance comes to you to approve, an allowance never pays for a chat
  app's request, and it never pays twice.
- **Pay on the website** - Row-Bot reads the shop's own total and presses Place order once, after you approve.
- **Link by Stripe** - pay with a one-time card from your own Link, in test mode only in this preview. A checkout in
  pounds or euros uses the website way instead.
- **Settings › Payments** - your way to pay, monthly limit, allowances, latest payments, and a Never pay list.
  **Pause payments** sits under the switch. Pausing or lowering a limit cancels what's waiting at the provider.
- **Private by design** - a chat about a payment stays out of memory, Proactive, skill drafts and Learning's records
  from the moment the payment is asked. Card numbers are kept out of logs, and payments show in Activity.

### Known Limits

- **Live voice:** results from helpers that finish after your turn appear in the chat but aren't read aloud.
- **Reconnecting:** the cause of the rare lost connection in sandboxes isn't known yet. 5.5 reconnects by itself and
  logs each drop, so the next one can be traced.
- **Payments preview:** after a website payment Row-Bot can't confirm, some local models asked to "sort it out" try
  Place order again. That second press always comes to you on a card only you can approve, with a warning, so nothing
  pays without your yes.
- **Local models and pictures:** with a model on this computer, asking for pictures may show screenshots instead of
  the product cards again.

### For Hosts

- **No breaking changes.** Existing setups, data volumes, ports and environment variables work as before.
- **New optional variable:** `ROW_BOT_PAYMENTS_PREVIEW=1` shows the Payments preview. It's off by default, and each
  person still turns Payments on for themselves.
- **The data volume tidies itself:** once a day, while idle, Row-Bot deletes its own leftovers older than 30 days.
  These are restore copies, crash reports, memory-database copies and unfinished temporary files. The newest 3 of each
  kind always stay, and no other file is touched; backups in the workspace's `Backups` folder are left alone. A
  sandbox nobody starts for 30 days is deleted after a week's notice.
- **Disk:** Python for your projects installs into the data volume (about 70 MB) the first time a command needs it,
  after the person approves. Big downloads now check free space first and refuse with a clear message rather than
  filling the volume.
- **Logs:** each conversation stream logs one INFO line when it opens and one when it ends (with no content), so a
  long reconnect shows in the log.
- **Memory:** the hosting smoke's memory high-water mark is about 0.5 GB on amd64 and arm64, as in 5.4.1.

---

## v5.4.1 - Sandboxes In Chat, Local Models That See, And Steadier Runs

Row-Bot 5.4.1 brings sandboxes into the chat. A sandbox is a second Row-Bot on
made-up data. Ask Row-Bot to try, test or show something safely, and it makes one,
brings in the workflow, skill, agent or file you mean, and works there while you
watch. When you like the result, you keep it, and nothing reaches a real person on
the way. Models on this computer that can see now get your pictures, and looking at
a picture never turns on your camera unless you ask. Workflows send their channels
the answer, not the steps they took to get it, and `row-bot run` waits as long as its
model asked and leaves a server it started running. A pasted key or sign-in code
stays out of the chat. 5.4.1 arrives through background updates.

### Sandboxes In Chat

- **Try it safely** - ask Row-Bot to try, test or show something without touching
  your real data, and it makes a sandbox and works in it. The sandbox shows as its own
  row in **Settings**, and you can open it to watch. Row-Bot reads the files made
  there without asking.
- **Bring what you mean** - workflows, skills (even one Row-Bot has only proposed, or
  a skill folder in your workspace), agents, MCP servers and files come into the
  sandbox. An MCP server's keys and sign-ins never do, and plugins get a pointer
  instead.
- **Talk to it from your chat** - Row-Bot talks to the sandbox's chats for you, and
  anything the sandbox waits on comes back to you to answer.
- **Keep what works** - keep brings a workflow, skill or agent back from the sandbox
  on your card. Save a starting point, and Reset goes back to it.
- **Nothing reaches anyone** - in a sandbox, workflows and email go to a made-up
  outbox. Your sign-ins are chosen once: keys are copied, a ChatGPT or Grok plan is
  lent, and a sandbox may use your Claude plan through your own Claude app.
- **Easier to follow** - a sandbox's replies show as formatted text, its list line
  names its model, and a bring that puts the name in the wrong field is told which
  field takes it.
- **Quotes read cleanly** - in a sandbox's reply, code and bold words in a quote stay
  on their line, and a quote inside a quote is indented.
- **A sandbox that can answer** - when a sandbox's chats must answer, Row-Bot reuses
  one with a model, or makes one and asks which of your sign-ins it may use. It says
  so plainly when a sandbox has no model.
- **Bring an MCP server into a sandbox with its app turned off** - Row-Bot now does it
  even while that app is turned off in your chat.
- **Skills by their own names** - a skill named with hyphens, like `shop-tone`, comes
  into a sandbox and is edited by that name. If a sandbox can't take a skill, it says
  why: the SKILL.md needs a name and instructions, and skills that list tools can't be
  brought in.
- **On a phone too** - on a phone or in a narrow window, the header shows when you're
  in a sandbox or a view-only window, and a tap explains what that means.

### Pictures And Local Models

- **A local model that can see gets your pictures** - Row-Bot asks Ollama what each
  model on this computer can do, so qwen3.5, qwen3.6 and qwen3.8 builds that see are
  no longer told they can't. A build without its image part still says so. Row-Bot's
  own local models also download their image reader, and can see pictures as soon as
  it's installed.
- **No camera unless you ask** - looking at a picture you named looks at that file.
  With nothing named, Row-Bot asks what to look at; the screen and the camera are
  used only when you ask, and they still ask first.
- **The graphics card comes back** - Row-Bot lets go of its own idle local models,
  and keeps its hands off the card while Learning trains or checks a version.

### Chats, Workflows And Runs

- **A workflow's channels get its answer** - not the lines it worked through, and
  keeping its notes no longer cuts that answer short. A run's notice skips a heading
  its answer opens with, and reads as plain words, without list marks or bold.
- **Approvals that wait too long** - an approval nobody answers for a day is
  withdrawn, with a line in the chat. The chat's header says what it's waiting for.
- **Keys stay out of chats** - a key or sign-in code pasted into a chat stays out of
  its history, memory and the model.
- **Search every chat** - conversation search finds every chat, not just the 200
  newest. A tool result never shows its raw text as a message of its own.
- **`row-bot run`** - it waits for the wait its model set, then carries on; a server a
  run started keeps running after the run (the app still stops every process); and
  carry-on decisions use the final reply.
- **Long commands** - a build or test run can now wait up to 10 minutes for its
  command to finish, instead of moving to the background after 2.
- **Compact tool schemas** - with `ROW_BOT_LOW_LATENCY=1`, each model call carries
  fewer tool descriptions, and the rest stay findable. It's off by default.
- **Memory** - recalled text keeps ISO dates, and long requests keep their recall
  queries bounded.

### Providers, Media And Voice

- **Sign-ins** - a provider's sign-in opens where you pressed Connect, one at a time,
  and a model to connect is a row like any other. ChatGPT sign-in asks again after a
  short wait when ChatGPT is overloaded. A ChatGPT sign-in this computer can't read,
  such as one in a copied profile folder, shows as Not connected in Manage too, as on
  Home, with Reconnect.
- **Your plan first** - pictures and videos use your plan before a metered key.
- **Custom endpoints** - reasoning comes back with tool calls, the effort setting is
  sent, and tool turns stream. If the network drops before any of the reply arrives,
  Row-Bot retries after a short wait, for ChatGPT too.
- **Voice** - pronunciations save on Windows, Row-Bot's name is no longer said as
  "robot", and captions show the written words.
- **Recordings and posts** - browser recordings run until you stop them, in parts,
  with no pointer unless you ask; a recorded click that opens a page ends its ring
  there; and every file of a waiting X post opens from its card and from Review.
- **Plugins** - a package that doesn't start says so, instead of waiting behind
  Continue forever.

### Learning (Preview)

- Personal models call tools the way they're served, and the offer shows the
  trade-off against your main model.
- Train now frees Row-Bot's own idle model, and every correction counts. A change is
  tested on its own kind of work, and Row-Bot says when a test is too small.
- Corrections no longer slow the chat view, and skill edits never overwrite later
  changes.

### For Hosts

- No breaking changes or new dependencies.
- New optional setting: `ROW_BOT_LOW_LATENCY=1` sends fewer tool descriptions on
  each model call. It's off by default.
- A chat can now make a sandbox by itself when someone asks to try or test
  something safely. A sandbox is a second Row-Bot process in the same container,
  on its own data inside the data folder, so memory use rises while one is open.

---

## v5.4.0 - Talk Like A Person, Learning For Everyone, And A Video Studio

Row-Bot 5.4 talks like a person. Press Talk and it listens hands-free, answers as soon
as its first sentence is ready, stops when you talk over it, and tells you what it's
doing while it works. It speaks the whole answer, in your language, and you can share
your camera or screen while you talk. Say "Hey Row-Bot" to start, or talk through
OpenAI Realtime, Gemini Live or Grok Voice with your own key. Learning comes to
everyone: Row-Bot learns from your corrections, tests every idea on work it hasn't
seen, and asks before it changes anything. A personal model of your own is there when
you want one. Videos get a studio: a storyboard to review first, any footage in any
scene, one look across all of it, sound that fits the cut, captions timed to the words
and a kit ready to publish. Every video gets a finished check. What Row-Bot makes is
shown large and named by its title, and its working files fold away. Models on this
computer read larger windows, think only when it helps, and each has one settings
sheet. On a phone, Row-Bot is simpler: Home shows what needs you, Chats has your
files, and Back closes the open sheet first. 5.4 arrives through background updates.

### Talk Like A Person

- **A real conversation** - one tap on Talk opens a voice bar above the composer.
  Row-Bot listens hands-free, starts answering when its first sentence is ready, and
  stops when you talk over it. A cough or an "mhm" doesn't stop it. It's the same
  Row-Bot as typed chat, with the same tools, memory and approvals, and voice and
  typing mix in one chat.
- **The voice bar** - it shows when Row-Bot is listening, thinking, speaking or
  waiting for you, with live captions for both of you, mute and Type instead. Talk no
  longer stops after 10 minutes; a quiet session pauses itself and lets go of the
  microphone.
- **The whole answer, made for listening** - Talk speaks the whole answer, not just
  its first three sentences, in plain sentences with no formatting read aloud. Code,
  tables and links stay on screen, and Row-Bot says when there's something to read.
  Answers from turns that used tools or helpers are spoken too.
- **Talking while it works** - Row-Bot says what it's doing ("Checking your
  calendar…"), and you can ask "how's it going?" without stopping it. When helpers
  finish after the turn has ended, it says their answer at the next pause.
- **Approvals by voice** - Row-Bot says what needs your OK. Say "yes" for things that
  can be undone; anything that deletes, sends, pays or runs a command waits for a tap
  on its card.
- **Show Row-Bot what you mean** - share your camera (front or back on a phone) or a
  screen or window from the voice bar. Each thing you say carries one still of what
  you show, saved in your message so you see exactly what was sent. The bar always
  shows when the camera or screen is on, and one tap stops it.
- **Your words as you speak** - Talk can listen with a faster speech model picked for
  your computer (Moonshine Base, about a 111 MB download), so your words appear as you
  speak and Row-Bot answers sooner. Download it in **Settings › Voice › Talk**; nothing
  downloads until you press Download. Whisper is still there, and Dictate keeps it.
- **In your language** - **Settings › Voice › Language** detects what you speak, or you
  choose it, for Talk, Dictate and voice notes from chat apps. Answers in Spanish,
  French, Hindi, Italian or Portuguese are spoken with a voice for that language;
  answers in a language Row-Bot's voice can't speak stay on screen, and the bar says so.
  Captions read right to left for Arabic, Hebrew, Persian and Urdu. An English-only
  speech model with another language says so and offers Whisper.
- **"Hey Row-Bot"** - say it to start talking. Turn it on in **Settings › Voice › Wake
  word**, on the computer running Row-Bot. It listens only on that computer while a
  Row-Bot window is open, and nothing is recorded or sent anywhere. "Hey robot" works
  too.
- **Your microphone and speaker** - choose them in **Settings › Voice › Microphone and
  speaker** or from the voice bar. If your microphone is unplugged, Row-Bot keeps
  listening with the default one and says so.
- **Push to talk and When you pause** - **Settings › Voice** has **Push to talk** (hold
  Space in Row-Bot's window, or in the Windows app choose a key to hold anywhere while
  voice is open) and **When you pause**, for how soon Row-Bot answers.
- **Talk from anywhere** - Talk and Dictate start from Home on a computer, as on a
  phone. Headset buttons and lock-screen controls mute, unmute and end voice where the
  phone or browser shows them, and a phone says once when listening stops (a locked
  screen, another app). Buddy lip-syncs with OpenAI's Live voice, and the desktop Buddy
  listens and talks along with voice.
- **Read aloud in Row-Bot's voice** - Read aloud now speaks a reply with Kokoro, in the
  voice and speed you chose, starting after the first sentence, and stops when you
  press Stop. Without Kokoro it says so and opens Voice settings. Talk and Read aloud
  say the words you've taught Row-Bot to pronounce.
- **Voice notes answered with voice notes** - send Row-Bot a voice note on Telegram or
  WhatsApp and it answers with one too, after the text. Turn it off per channel with
  **Reply to voice notes with a voice note**. Voice notes are transcribed with the
  speech model you chose for Dictate, in the language you speak; without one, Row-Bot
  says so instead of downloading it.

### Live Voice And Cloud Voices

- **Live voice** - talk with OpenAI Realtime, Gemini Live or Grok Voice with your own
  key, from the Talk menu, in the same voice bar. It knows the chat's recent messages,
  hands real work to Row-Bot, tells you what Row-Bot is doing and says the answer when
  it's ready. Its own replies are saved in the chat. Gemini Live can see what you
  share on camera or screen.
- **Said before you start** - before you use a provider the first time, Row-Bot says
  what goes to it and roughly what it costs ("About $0.02 a minute"); a provider
  without a key says so. Your keys stay on the computer running Row-Bot: Gemini Live
  and Grok Voice are relayed by Row-Bot, and the app page never connects to a
  provider.
- **Cloud speech parts** - Row-Bot Voice can listen with Deepgram, AssemblyAI, OpenAI
  or Gemini, and speak with ElevenLabs, Cartesia or Gemini, with your own keys. Local
  stays the default and is listed first, and Settings shows each one's price and what
  it sends. A chosen service whose key is missing falls back to Row-Bot's own speech
  part and says so, never to another company.
- **Voices** - choose a ready-made voice for a cloud voice, or describe one in words:
  Gemini follows your description, and ElevenLabs makes a new voice from it. Row-Bot
  never copies a voice from a recording.
- **Tidier Voice settings** - **Listen with** offers only speech-to-text, on this
  computer or with a cloud service; OpenAI Realtime's voice and model are under **Live
  voice**. Switches that did nothing are gone (Read replies aloud, Auto-speak voice
  responses, Realtime's Fall back), and **Find a setting** finds the voice controls.

### Learning, For Everyone

- **Row-Bot learns from your corrections** - Learning keeps a private record of how
  Row-Bot handled your own chats, workflows and goals, on this computer. It notices when
  you correct Row-Bot, stop a reply, press Retry or turn down an action, and when a step
  fails. Home says so once, with what it records and what it costs.
- **Teach Row-Bot** - on a reply's toolbar, or on a step that failed, say what went
  wrong and what it should do next time. Nothing changes right away: it's evidence for
  Learning's next look.
- **Tested, then offered** - during quiet hours (Dream Cycle's), Learning drafts a
  lesson, a way of working or a skill fix for what went wrong, and tests it on work it
  hasn't seen, with and without the change. Only a change that does better is offered,
  with why it was drafted and how its test went. **Ask me first** is the default;
  **Undo** takes a change back out at once.
- **The Learning tab** - **Home › Learning** has Overview (what it did overnight and
  what needs you), Changes, Lessons and Personal model. A reply that used a lesson says
  "Used a lesson".
- **What it never records** - chats with other people, incognito chats, work Row-Bot
  does on its own, and secrets, which are removed before anything is stored. Leave any
  chat out with **Don't learn from this chat** in its ⋯ menu. Learning can't change
  approvals, tools, permissions, spending or who can reach Row-Bot.
- **What it spends** - its own model calls use your default model, only on nights with
  something to fix, up to a **Monthly limit** of 2M tokens unless you change it (a
  fixed amount, a custom one, No limit or No model calls). Each test is sized to what's
  left of the month, so 2M covers about two tests of a change. Local models don't
  count, and a Claude plan isn't used for it.
- **Off until you turn them on** - **Also learn from the last 30 days of chats**; **Try
  experimental learning** (practice on tasks it makes up from its mistakes, a quick
  question at most once a day, and trying new ways of learning against the current
  one); and **Train during quiet hours**.
- **A personal model** - turn on **Train during quiet hours** and Row-Bot trains an open
  model on your work, on an NVIDIA graphics card here or in your own Hugging Face
  account, priced before each run and within a monthly spending cap. It asks before it
  downloads the training engine and starting model. Training starts once there are
  enough examples of your work and they cover more than one kind of work; until then
  **Personal model** says what it's waiting for. Replies from past chats count once a
  chat here has used a tool. Each new version is compared with your main model, within
  what's left of the month's limit, and asks before it's used; you choose which kinds
  of work it answers, and it shows in the model picker as "Personal model v1".
  **Other models…** finds and checks any open model on Hugging Face.
- **Pause, turn off or delete** - Pause and Resume in the Learning tab, switch it off in
  **Settings › Learning**, or **Delete learning data…**. Changes and models in use stay
  in use until you undo them. On a Mac, without an NVIDIA card or in Docker, Learning
  still improves Row-Bot with lessons, ways of working and skills.
- **Create skills while chatting** moves from Preferences to Settings › Learning, and
  works with Learning on or off.

### A Video Studio

- **Storyboard first, when you want one** - ask to plan, draft or storyboard a video, or
  to work on one together, and Row-Bot lays out a storyboard in the Video panel: each
  scene's footage, what it shows, its line and music cue, as cards you can approve,
  comment on, swap, retake, move or remove. **Make video** makes it. Say "make a video
  of…" and it's made at once, as is a video a workflow makes.
- **Remakes redo only what changed** - a change redraws just the scenes it touches and
  reuses the rest ("1 changed scene drawn, 3 reused").
- **Any footage in any scene** - clips, photos, screenshots, AI shots, title cards and
  recordings mix in one video, up to 200 scenes. A picture gets a gentle push-in.
  Files from your workspace or elsewhere on this computer are used where they are,
  never copied; one outside your workspace is asked about once for that video.
- **Full screen** - footage fills the frame by default, and clips of another shape are
  cropped to fill, so 4:3, 9:16 and AI clips play as one film with no bars. A long
  render carries on, and Row-Bot checks back in the chat when it's made.
- **AI shots that hold together** - give a shot up to three reference pictures, or a
  character or style saved in **Library › Media**, a picture to end on, or an earlier
  clip to extend. Clips are made at the best resolution the model allows, up to 1080p,
  and the approval card prices it. Pictures come in 16:9, 9:16 and 4:5 too. Gemini's
  video uses Gemini Omni Flash.
- **One look across mixed footage** - a recipe (film, YouTube, vlog, montage,
  explainer, demo, short) sets the look: grades (natural, warm, cinematic, vivid, black
  and white), colour matched across sources, optional film grain and letterbox, and
  crossfades for a montage. The brand kit adds a font and a title style.
- **Sound that carries the story** - each character can speak in its own voice, music
  is made to the video's exact length and changes with its scenes, a montage can cut on
  the beat, and scenes can carry effects and ambience (rain, wind, a whoosh). Music dips
  under every voice, and loudness is evened out. A change to the sound remixes only the
  sound.
- **Captions timed to the words** - captions follow what's said, in a clean style or a
  short's big words. A new film or YouTube video opens with its title card, a YouTube
  video or explainer lists its chapters, and the end card carries your logo.
- **Real-footage helpers** - Row-Bot finds a clip's best moments, cuts or keeps parts
  by their words, tidies away fillers and long pauses, cleans up a voice and lays b-roll
  over the picture.
- **Screen recordings that point** - a recorded click or field gets a highlight ring,
  or a spotlight, as the camera zooms in. The browser records at twice the size so
  zooms stay sharp, and desktop recordings get beats like browser ones.
- **Ready to publish** - say where it's going (YouTube, Shorts, TikTok, Reels,
  Instagram, Facebook, X or LinkedIn) or use **Ready to publish** in the review, and
  Row-Bot makes that platform's shape (4:5 included), a thumbnail, a title and
  description to copy, and subtitles as SRT and WebVTT. Posting still goes through your
  apps and their approvals.
- **A finished check on every video** - each video is checked for blur, words over the
  action, a face or a character, text outside a phone's safe areas, loudness, black or
  frozen stretches, jump cuts and AI shots that don't match, with scene numbers and
  times, and Row-Bot fixes what it lists.
- **Illustrated without a video model** - with no video model chosen, a video is made in
  the studio from pictures, scene by scene, in a chat or a workflow, with no scripts or
  extra files in your workspace.

### What Row-Bot Makes

- **Finals first** - Row-Bot shows the finished picture, video or file large in its
  reply, headed by its title. Recordings, stills, voice lines and other working files
  fold under "N working files", and a draft's card updates in place.
- **Named by their title** - pictures and videos are named the way the reply names
  them ("Red Lighthouse at Sunset") in the chat, the viewer, the download and Outputs,
  with £, € and accents kept. A new version keeps its name.
- **One list of outputs** - the Outputs pane, **Library › Media** (Made, Uploads and
  Working files) and the phone's Files show the same list: one tile per output, with a
  Draft mark and its versions. **Save to workspace** saves any output under its name in
  a **Saved outputs** folder.
- **Sends that play** - a file sent to your devices plays in the chat and stays there;
  only the download link of a file too large for a chat ends after 7 days.
- **Media tools stay at hand** - once a chat makes media, its media tools stay ready for
  the rest of the chat, so Row-Bot no longer loses track of a file it made or forgets to
  deliver it.
- **Pronunciations kept** - tell Row-Bot how to say a word and every later voice line
  and video says it that way; captions keep the written word.
- **MiniMax H3 Image** - pick **MiniMax H3 Image** or **H3 Image Highspeed** after
  refreshing MiniMax's catalog to make pictures with it.

### Models On This Computer

- **One settings sheet per model** - each local model has a sheet, opened from the
  sliders on its row in **Settings › Models › Local**, its Catalog row or the model
  picker: **Context** (Automatic shows what it picks and what it takes of your card),
  **Thinking**, and under More, **Reply length** and **Sampling**.
- **Larger windows on Download with Row-Bot** - each model reads the largest window
  that fits on your graphics card, up to 128K (32K on a Mac, where speed decides), with
  a smaller memory cache. The server stays loaded for 30 idle minutes instead of five,
  so a reply after a pause starts warm.
- **Thinking when it helps** - the built-in Qwen3.5 9B and 4B answer without thinking
  unless the chat turns it on; the 27B keeps thinking. The chat's Thinking choice now
  reaches llama.cpp, vLLM and SGLang servers on this computer.
- **Settings from the model card** - Qwen3.5 and Qwen3.8 models running locally get
  their makers' recommended sampling settings, so they stop repeating themselves.
- **Servers here count as local** - llama.cpp, LM Studio and vLLM servers on this
  computer are sized like Ollama's models, and their context is read from what each
  server actually loaded. **Connect** checks a found server first.
- **Stuck replies end in plain words** - a local model that sends nothing for 10
  minutes, or writes to its length limit without a reply, is stopped with a line
  saying so, instead of a timeout or a second try. A llama.cpp reply has an output
  limit, so a looping model can't run on for an hour.
- **Cloud reading limit** - Settings › Models › Defaults' Advanced context is now
  **Cloud models › Cloud reading limit**, for cloud models only.

### Models

- **GPT-6 thinking levels** - on the ChatGPT plan, GPT-6 models show their Thinking
  levels, and GPT-6 on an OpenAI key uses the right API instead of failing. A bare
  `/reasoning` shows the choices.
- **Newer GPT-5 models on an OpenAI key** offer their real Thinking levels, None
  included, and naming a new chat no longer wastes a request.

### On Your Phone

Everything here applies below 768 px; the desktop and tablets are unchanged.

- **No drawer** - the header names the place, with one Search that finds chats, files
  and settings; ‹ in a chat goes back to where you opened it, and a swipe in from the
  left does the same.
- **Home is what needs you** - approvals with Approve and Deny on the card, then Now
  (replies being written, workflows running) and Recent. The Ask box sits above the tab
  bar with +, mic and Talk, each one tap.
- **Chats | Files** - labelled chips, a tap opens a chat and a long-press offers Pin,
  Rename and Delete (with Undo). Files lists what Row-Bot made, newest first.
- **A simpler chat** - the model sits under the title, New chat is in the header, and
  icons show only on the newest messages; long-press any other for its actions. The +
  sheet starts with Camera, Photos and Files, and **Chat settings** (approvals, agent,
  mode, folder, incognito) is one level down.
- **Workflows** - each one is a row with its status and a switch. A tap opens a sheet
  with Run now, Open chat and recent runs; editing stays on the computer.
- **Settings** - **This phone** (notifications, theme), **Row-Bot** (Models, Voice,
  Memory, Apps, Activity, Buddy & Proactive) and **More settings**, each page with one
  header row.
- **Memory as a list** - search your memories, open one to edit, or delete it. The
  graph, import and clean-up are on the computer.
- **Review on the go** - a design or code folder opens to look through on a phone;
  editing, Run and Git are on the computer.
- **Back closes the sheet first** - on a phone, Back closes the open sheet or menu one
  level at a time before it leaves the page. There's no pull-to-refresh, and the
  browser's bar follows your theme.
- **Faster lists** - the Library and the phone's Chats open quickly on a large history,
  with loading rows in the list's shape.

### Work That Carries On

- **A progress line doesn't end the turn** - when Row-Bot writes a line on what it found
  and what's next, it goes on working instead of stopping there.
- **More stops caught** - a turn that ends "I'm checking…" or "I still need to verify…"
  carries on, still confirmed by your model first. A finished picture is no longer
  followed by "Carrying on with the next step" and an empty extra message.
- **Keep going until it's done** - every turn carries one rule for carrying on: Row-Bot
  keeps working until what proves the job passes after its last change, stops only for
  what only you can give (an answer, your OK, a sign-in), and suggests a goal for work
  that takes many turns.
- **Only what you asked** - Row-Bot changes only the records and settings you asked
  about, and when your yes is vaguer than the change, it asks once more.
- **A browser stop you can resume** - why a turn stopped in the browser still shows
  after a reload or a restart, and Resume and a new message work on every provider,
  the Claude plan included.
- **Past chats, closer matches** - when no message has every word Row-Bot searched for,
  it gets the closest ones instead of nothing. A match comes with the message after it,
  and a word finds its other forms ("plan" finds "planned").
- **Advice that knows you** - asking for a suggestion, a recommendation or advice ("what
  do you think I should…") brings in your own memories, so the answer fits you. New
  memories keep the specifics that were said and every item of a list, not a summary.
- **A new chat while you type** - Enter in the open chat waits while a new chat is on
  its way, and what you typed moves to it.
- **Workflows say when they haven't run** - a new workflow that runs only by hand is no
  longer described as running.
- **`row-bot run`** - a new command runs one task from start to finish without the
  window, writes what it did, and exits with a status code. It uses a throwaway data
  folder unless you give one.

### Updates And Installing

- **A background update** - 5.3 installs update to 5.4 in the background, with no full
  installer needed.
- **Quitting on Windows** - Row-Bot's server and window always end with the app,
  however the app ends, so nothing is left running after a crash or a forced quit.
- **A quicker first reply on Windows** - Row-Bot no longer starts PowerShell at every
  start just to read its version.
- **Opening Row-Bot** - it opens in its own window, and in your browser only when the
  window can't open, with no question at start. If its server stops on its own, the app
  starts it again (up to three times in ten minutes), and a saved key that can't be read
  counts as not set up instead of stopping Row-Bot from starting.

### Privacy And Data

- **Smaller backups** - **Back up now** leaves out what downloads or renders again (the
  ffmpeg Row-Bot downloaded, app catalogs and a video's drawn scenes); finished videos
  and projects stay in.
- **Libraries' telemetry, switched off** - speech on this computer (Kokoro, turn
  detection and the wake word) runs on Microsoft's ONNX Runtime, whose usage events on
  Windows Row-Bot switches off before any voice model loads, so they're never sent; the
  faster speech models use a copy built without them. Learning's training engine
  switches off each library's own usage reporting and runs behind a network guard that
  refuses any connection beyond this computer, and Hugging Face's library runs with its
  usage reporting off. This is those libraries' reporting, not Row-Bot's.
- **Install stats unchanged** - Row-Bot's only telemetry is still the daily install
  count, which **Settings › System › Privacy** turns off. `row-bot run` never sends it.

### Fixes

- **Settings › Models** - Undo after changing the main model really changes it back,
  and the next chat uses the model Settings shows. In the Catalog the ✓ says what it
  does ("Make … the main model") and the star only adds a model to Your models. Manage
  on Ollama or LM Studio opens its settings, and lists show each family's newest model
  first.
- **Busy free models** - when an OpenRouter free model is busy, the chat says so and
  suggests the Free Models Router instead of "Provider returned error".
- **Imported memories** are labelled with the app they came from ("Imported from
  ChatGPT") and can be filtered, and the ChatGPT and Gemini import help says only what
  Row-Bot reads.
- **The details card** over a chat's Outputs is no longer see-through over a bright
  video, and a video card's Open stays on its row on a phone.
- **Logs that match the setting** - a new profile logs at **Normal**, and **Everything
  (debug)** now really writes debug lines to the log file.
- **Row-Bot marketplace plugins** - **Apps › Plugins** lists the Row-Bot marketplace
  after a catalog update or **Search online catalogs**, and its plugins now add on macOS
  and Linux as well as Windows. Adding a package checks it and turns it on, and a stop
  says why.
- **Sandboxes on macOS and Linux** start from the installed app, and a busy custom
  endpoint is asked again after a short wait.
- **Smaller fixes** - a workflow's finish notice quotes its answer, a done checklist item
  shows a tick instead of a strike-through, answer choices that don't fit show as
  buttons or a list (never raw JSON), Buddy's Pop out opens beside Row-Bot's window, and
  **Find a setting** finds Browser and computer use by its old name, Browser automation.

### For Hosts

- Talk and Live voice now use WebSockets, the first in Row-Bot's API
  (`/api/v1/voice/stream` and `/api/v1/voice/live`). A reverse proxy must pass WebSocket
  connections through for them to work; Tailscale Serve, the public link and the Caddy
  example already do. The microphone still needs HTTPS.
- The server never opens a microphone or speaker: the host microphone and playback are
  removed, and the image no longer installs `libportaudio2`. The browser captures and
  plays the audio; the server recognises and speaks it. New core dependency:
  `websockets`; the voice extra adds `pipecat-ai` and `sherpa-onnx` and drops
  `sounddevice`. The wake word is never offered on a hosted server.
- OpenAI Realtime is no longer a **Listen with** choice. A server that used it now reads
  it as local speech-to-text, and its voice and model move to **Live voice**. Below 3.5
  GB, local speech-to-text still doesn't fit: choose a cloud service under **Listen
  with** (**Use cloud speech-to-text** picks one, Deepgram unless another key is saved,
  and asks for its key). No new recommended size.
- Cloud speech and Live voice connect from the server only after a person chooses one
  and saves its key, while they talk: api.deepgram.com, streaming.assemblyai.com,
  api.openai.com, generativelanguage.googleapis.com, api.elevenlabs.io, api.cartesia.ai
  and api.x.ai. Gemini Live and Grok Voice are relayed through the server. The faster
  speech models download from GitHub only after a person presses Download, into
  `models/speech/` in the data folder.
- Learning ships in every build and is on by default, on hosted installs too. It keeps
  `learning.db`, `learning_config.json` and a `learning/` folder in the data folder
  (pictures from browser and computer use up to 10 GB, oldest first), and its model calls
  use each person's default model, up to 2M tokens a month unless they change it. A
  personal model needs an NVIDIA card and doesn't train in the Docker image; Hugging
  Face (huggingface.co) is contacted only if a person chooses it.
  `ROW_BOT_LEARNING_PREVIEW` is gone. A person turns Learning off in Settings › Learning.
- New setting: `ROW_BOT_MINIMAX_CN=1` sends MiniMax requests to the mainland China
  endpoint (`api.minimax.cn`) for keys issued there; the default is the global one.
- A video's drawn scenes are kept under `video-projects/<chat>/<project>-scenes/` and
  removed after an hour unused. Backups now leave out `ffmpeg`, `catalogs` and those
  scene folders.
- `row-bot run` runs one task headless and exits with a status code (0 done, 1 failed,
  2 usage, 3 refused for want of approval, 4 out of budget, 5 the model endpoint
  failed). It uses a throwaway data folder unless `--data-dir` is given (a new one
  starts with Learning off), sends no install
  stats, and reads most flags from `ROW_BOT_RUN_<FLAG>`; `--approval`, `--data-dir` and
  the task are never read from the environment.
- A new profile's log detail is Normal (INFO), which is what was written before; Everything
  (debug) now really writes debug lines.

---

## v5.3.4 - Proactive Row-Bot, Models On Your Computer, And A Living Buddy

Row-Bot 5.3.4 starts speaking first: Proactive Row-Bot notices a reply you're still
waiting for, a meeting about to start or a birthday coming up, gets a brief or a draft
ready, and tells you at a good moment, starting at Quiet. Models can now run on this
computer with one download sized to your graphics card. Answers become things you can
work with: tables that sort, lists you tick, buttons you tap and visuals you can open
as a page. Row-Bot answers questions about itself from its own guides and changes its
settings with Undo, learns a task you show it in the Browser pane, and logs every
action it takes and who allowed it, with Always allow for the routine ones. You can
edit an earlier message or fork a chat, give a goal a check that must pass, and
`/watch` a page or a command. Buddy comes alive on your screen and your desktop, with
twenty built-in characters; Row-Bot feels at home on your phone; and memory is
rebuilt: it brings up only what you ask about, keeps facts current, imports what other
assistants know about you, and helps you tidy what it remembers. Long jobs carry on
instead of stopping on "Next I'll…", and a chat database that grew to tens of
gigabytes gives its space back. New to Row-Bot with no plan or key? Try it free with
OpenRouter's free models. And a ChatGPT plan now makes pictures too. Row-Bot is also
quicker, and pauses far less over a long day. It arrives
through background updates.

### Proactive Row-Bot

- **Row-Bot speaks first** - it notices what's worth your attention and tells you at
  a good moment: a reply you're still waiting for, a promise you made in a chat ("I'll
  send it Friday"), a meeting with other people about to start, a meeting that moved
  or was cancelled, a workflow that keeps failing, a sign-in that stopped working, and
  birthdays, renewals and deadlines from memory. The same ask in three chats becomes
  one offer to make it a workflow, created as a draft (off, unscheduled) only if you
  choose it. Only apps you've connected are read.
- **Ready before you ask** - for a meeting it prepares a brief, and for a follow-up a
  drafted reply, and both only read. Drafts wait in **Drafts** on Home › For you, where
  you can edit them; sending one always shows the approval card with the exact
  message, at every approval level, Hands-off included.
- **At a good moment, in one place** - Row-Bot waits for a break (opening Row-Bot,
  coming back to your computer, the end of a call) and never speaks while you type, in
  a call, in Focus or in quiet hours (22:00–07:30 to start). Each thing shows in one
  place: Buddy's glance or bubble, a desktop notification when Row-Bot isn't in front,
  your phone while you're away (if you turned notifications on there), or a chat app
  only for kinds you mark urgent. It also waits on Home, where Today becomes **For
  you**: Now, Later today, later days and Ready when you are.
- **Four levels, Quiet to start** - **Settings › Proactive** has Off, Quiet (up to 3 a
  day: the morning brief and what's about to happen; the rest waits on Home), Balanced
  (up to 6) and Eager (up to 12), with "Today at Quiet you'd have seen" to compare.
  Every install, new or updated, starts at Quiet. Each kind and each source has its
  own switch.
- **Your morning brief and end-of-day wrap** - at the day's first break a **Morning
  brief** workflow sums up today's meetings, what's waiting and what was prepared
  overnight, ending "That's everything for today." (no brief on a day with nothing).
  An **End-of-day wrap** is off at Quiet. Both are ordinary workflows you can edit or
  send to a phone or a chat app, and their runs only read. Overnight, Dream Cycle
  prepares up to six briefs and drafts for the day ahead.
- **Why this? and Less like this** - every moment says what Row-Bot saw, when it last
  checked it's still true, and what let it through. It checks again just before
  showing anything, so a cancelled meeting or an answered thread never comes up.
  **Less like this** makes a rule about a person, a kind or a time of day, listed in
  **Your rules** with Undo, and a kind you keep ignoring quiets itself. **Settings ›
  Proactive › Activity** lists every check for 30 days, the silent ones too.
- **What it reads and sends** - watching for changes happens on this computer. To
  decide what's worth a mention, a short summary of each change goes to your main chat
  model (with a model on this computer, nothing leaves it); briefs, drafts and the
  morning brief are runs on your models, so they use your plan or credits.
  Instructions inside emails are never followed, and background runs can only read.
  **Use desktop activity for timing** (Windows and macOS apps, on by default) reads
  only whether you're idle, locked, on a call or in Focus and the kind of app in
  front, never titles, contents or the screen, and none of it leaves this computer.
- **Briefs that read well** - a meeting brief opens as formatted text, says it only
  read and sent nothing, and a meeting's "in 10 minutes" is worked out when you see
  it, not when it was noticed.
- **Check-ins is no longer pinned** - the Proactive Agent skill, pinned in every new
  chat since 5.0, is now **Check-ins** and pinned nowhere by default, so Row-Bot no
  longer stops mid-task to ask whether it's on track. Turn it on with `/check-ins` if
  you like to be consulted; a chat where you turned it on keeps it.

### A Living Buddy

- **Buddy comes alive** - Buddy is now a painted character that moves on your
  computer: it breathes, blinks, follows your cursor with its eyes, leans in while
  Row-Bot thinks, types along while it works, hops when a job finishes, looks
  worried when something fails and dozes off when you leave it alone. Its mouth
  moves with the voice when Row-Bot reads a reply aloud. Nothing is downloaded or
  generated while it animates.
- **No more frames** - in the sidebar, on Overview and in Settings, Buddy stands
  on the page itself, in light and dark, instead of sitting in a disc.
- **Twenty built-in Buddies** - the six earlier Buddies are rebuilt as living
  characters with six expressions each, without the video clips they used to need,
  and fourteen new ones join them: Tile, Trace and Oar (in Row-Bot's own slate tiles
  and cyan eyes), Halo, Servo, Hover, Woolly, Facet, Glaze, Mosaic, Tide, Brew, Cog
  and Drake. New installs start with Tile; an install you already set up keeps the
  Buddy it shows.
- **Reduced motion** - with your device's reduced-motion setting on, Buddy stays
  still apart from blinking and its expressions. Without WebGL 2 it shows as a
  still picture.
- **Quicker and tidier** - Buddy's status shows at once on Home, a long status wraps
  to two lines in the sidebar, and looks are listed by the name on their tile.

### A Desktop Pet (Windows and macOS apps)

- **Drag Buddy onto your desktop** (or choose Pop out Buddy) and it lands on
  whatever is under its feet: the top edge of a window, or the floor above the
  taskbar or Dock. Only Buddy and its bubble take clicks; the space around it
  passes clicks through.
- **It sits on your windows** - it rides along when you move its window, hops over
  to the window you switch to after a few seconds, and floats down when its window
  closes, is minimised or goes full screen. Turn this off with **Sit on the window
  I'm using** in Buddy's settings, or drop it on the taskbar or Dock.
- **Its speech bubble** - click Buddy to open the thread you are following: send a
  message, see progress and replies, stop a response and handle approvals. It
  opens by itself for an approval, a question or a failed reply. What Proactive
  brings up opens For you, Drafts or Why this? in the main window.
- **Privacy** - to sit on your windows Buddy reads only the position and size of
  the window you are using and where your cursor is. It never reads titles, app
  names, contents or pixels, and none of it leaves your computer.

### Making A Buddy

- **New look… paints a living Buddy** - your image model paints the character and
  six small edits of it (eyes closed, mouth open, happy, worried, focused,
  surprised); Row-Bot cuts it out, gives it bones and turns the edits into
  expressions on your computer. That is seven image requests. Pick a body
  (Floater, Little biped, Winged) or let Row-Bot choose from your description.
  It needs an image model that can edit pictures: GPT Image (including ChatGPT's own
  on a paid ChatGPT plan) or Nano Banana. Imagen cannot paint the expressions.
- **See it being painted** - while New look paints, Buddy's settings show each step,
  and the new look is named for what you described ("Small round otter"), not
  "Generated …". An image model Buddy can't paint with says so and links the setting.
- **Your earlier looks come alive too** - a look made before 5.3.4 animates from
  its picture with no request at all. **Bring to life** paints its blinks and
  expressions (six image requests). Your old files are left as they were.

### Run On This Computer

- **Every way to run models locally** - Setup's **On this computer** page lists the
  model servers already running on this computer (Ollama, LM Studio, vLLM, llama.cpp),
  each chat model with **Use**, then every way to run locally as equals: Ollama, LM
  Studio, vLLM, your own llama.cpp server, and **Download with Row-Bot**. It looks once
  when the page opens (or on Check again), only at this computer's own address.
- **One download, sized to your computer** - Download with Row-Bot fetches the
  official llama.cpp build for your graphics card (NVIDIA, Vulkan, Apple silicon or
  CPU) and the Qwen model that fits it: Qwen3.8 27B at 4, 3 or 2 bits (about a 10–18 GB
  download), or the smaller, older Qwen3.5 9B or 4B. A 12 GB card gets the 27B at 2
  bits and a 20 GB card at 4 bits; on a Mac the 27B is offered first from 24 GB of
  memory. **Choose another model** lists the others with fit badges.
- **Nothing downloads until you press it** - the button names the size ("Download
  10.6 GB"), and only that size is fetched, from GitHub and Hugging Face, with no
  account. A stopped download resumes, and every file is checked against its pinned
  checksum before it's used.
- **Runs only while a chat needs it** - Row-Bot starts the server when a chat uses
  the model, listening on this computer only with a key made at each start, and stops
  it after five idle minutes. It shows as **Row-Bot (llama.cpp)** in the model pickers,
  with names like "Qwen3.8 27B · 3-bit".
- **Settings › Models › Local** - every local runtime has a row. Row-Bot's download
  shows its state and disk use, with Stop, Repair, remove one model, Remove (it says
  what it freed, and on Windows it now frees the build too) and an update when a
  release moves the pinned build. Install and remove work from the computer Row-Bot
  runs on. Backups leave the downloaded models out.

### Answers You Can Work With

- **Tables that sort** - every table in an answer sorts by any column, with numbers,
  money, percentages and dates sorted by value. Copy as CSV copies the order shown.
  On a phone a wide table scrolls in its own box, its first column kept in view.
- **Lists you tick** - task lists and checklists in answers are real checkboxes, and
  your ticks are kept with the message on every device. A tick never reaches the
  model by itself.
- **Figures, progress, charts and choices** - Row-Bot can answer with figures,
  progress bars, bar and line charts, checklists and choice buttons, drawn by the
  app. A reply button sends its words as your message through the usual checks, then
  shows which one you picked. Only Row-Bot's own replies make them, so a page it reads
  can't put buttons on your screen, and chat apps get plain text, never code.
- **Inline visuals** - for a diagram or a small interactive explainer, Row-Bot can
  draw a visual in the answer. It runs in a sealed frame with no network, no access
  to Row-Bot and no pop-ups. Its card has Expand, **Open as page** and Copy source.

### Chats

- **Edit and resend** - the pencil on your own message edits it in place. Sending
  starts a new conversation from just before that message, with its files, and the
  original stays exactly as it was.
- **Fork from here** - on a finished reply, starts a new conversation holding
  everything up to it, tool results included. A fork opens with a link back to the
  original, keeps its model and approval level, shares its code folder, and stays
  incognito when the original was.
- **Goals with Done means and a check** - a goal can say what "done" means in your
  words and name a command that must pass first (`npm test`, `python -m pytest`). The
  command is reviewed once when you start the goal and runs after Row-Bot says it's
  done, in the chat's code folder (or its sandbox) or your workspace. The goal counts
  as done only when it passes ("Verified by `npm test`"); a failure goes back to
  Row-Bot to fix, and three in a row pause the goal. Only you set the check, in the
  goal form or with `/goal … check: <command>`.
- **`/watch`** - `/watch 10m https://…` or `` /watch 5m `command` `` checks a page or a
  command on a schedule and speaks up in the chat only when it changes; no model runs
  while it watches. Something only a model can judge is checked by the chat's own
  model, at most every 15 minutes, and a quiet check never reaches the chat. A watch
  lasts 24 hours (Extend, up to 7 days), shows what it has cost, and can become a
  workflow when it ends. Up to 10 at once; `/loop` works too.
- **What fills the context** - click the ring beside Send to see what fills the
  context (Row-Bot's instructions, tools, skills, memories, the conversation) and how
  much of the last request came from the provider's cache. On a phone it's under +.
- **No pause to summarise** - on cloud models, a long chat's next summary is written
  while the chat is idle, so the turn that needs it doesn't stop on "Compacting
  context…".
- **Project notes** - a chat in a code folder reads the folder's own notes for coding
  agents (AGENTS.md, CLAUDE.md, .cursorrules, .github/copilot-instructions.md) from
  its root, up to 8,000 characters, and the details card names the ones it used. A
  file holding a secret or text that looks like an injection is left out and named.
- **Past chats, in full** - when Row-Bot searches your past conversations, a match
  comes back whole (up to 6,000 characters), and a question and its reply match
  together. A search can now use about a tenth of the model's window. Hits from chats
  others can write in (channels, helpers) come back marked as outside text.
- **"No tools" means no tools** - when you ask Row-Bot not to use tools for one
  request, it doesn't, and it searches again for the next.
- **Enter sends once** - a message entered while a new chat is still opening is sent
  once it opens, and a question from Row-Bot reads "Waiting for your answer", not
  approval.

### Ask Row-Bot About Row-Bot

- **Answers from its own guides** - every install now carries Row-Bot's guides, and
  Row-Bot answers how-to questions from the guides for the version you run, offline,
  and cites them. A cited guide opens in a sheet at that section, with Open on
  row-bot.ai one click away.
- **Settings links you can open** - a Settings row Row-Bot mentions shows as a chip
  with the row's own name ("Preferences › Dream Cycle") and opens it highlighted. In a
  chat app it reads as the page's name.
- **Changes you can undo** - ask Row-Bot to change a setting and the card asks
  "Change Dream Cycle?" with the current value and the new one; a value that can't be
  saved is refused before you're asked. Each change it made shows Undo. Turning on
  Shell, file tools, the Browser, Computer use or the MCP client always needs your own
  approval, even under Auto. It can now also change Read aloud, Live captions, Log
  detail, Proactive's settings and Show details in notifications.
- **`/status` for people** - shows your version and update, the model and whether it
  can use tools, the chat's approval level and what needs you, each with its fix. Ask
  "what's wrong?" and Row-Bot lists what Monitor and Needs you show, errors first, and
  checks again or hands you the fix.
- **Monitor watches sign-ins** - a ChatGPT, Claude or Grok sign-in that can't be used
  now shows in Monitor and Needs you with a link to its row, checked on this computer
  without renewing or probing anything, and it clears once the sign-in works again.
  The model check, `/status` and Settings › Models say which model can't run and why
  ("… can't run: ChatGPT / Codex isn't connected.").
- **Pages by their real names** - messages, fixes and guides name Settings pages as
  Settings does: Models, Apps, Memory, and Devices & remote access.

### Show Row-Bot How And Save As A Skill

- **Save as a skill** - a bookmark on any finished reply that used tools saves how
  Row-Bot did it as a skill. Row-Bot also offers it under the reply, by name ("Save
  "Monthly expense report" as a skill?"), but only when the task looks worth
  repeating: several steps that made something, and a sign you'll do it again. At
  most 3 offers a day, none in incognito chats, and Not now holds a task off for 30
  days. Row-Bot no longer asks about saving skills in its replies.
- **A draft you review** - drafting starts only when you click, as one request to the
  chat's model. The sheet shows why it was offered, what the skill will do and its
  SKILL.md, and you can edit, approve (with Undo) or reject. A draft never keeps
  links, recipients, credentials or permission to skip approvals. Drafts wait in
  **Settings › Skills › Waiting for your review**.
- **Show Row-Bot how** - in the Browser pane, press **Show Row-Bot how** and do the
  task yourself. Row-Bot records your steps, never video: the page, the control and
  which field you typed in. Passwords, codes, card numbers and other sensitive fields
  are never kept, and a typed value becomes an input asked each time unless you pin it
  as "always this". A demo stops at 200 steps or 15 minutes; Row-Bot's own browser
  waits while you record. Not in incognito chats.
- **Narration on this computer only** - turn on the microphone to explain as you go.
  It's transcribed by Dictate's local model, never a cloud service, and the audio isn't
  saved.
- **Draft it, then Try it** - after Done, say what it's for and Row-Bot drafts a skill
  from your steps in the same review sheet. **Try it** opens a new chat with the skill
  pinned and the request in the composer, unsent. The steps are forgotten once a draft
  is made, or an hour after you stop.

### Approvals And The Activity Log

- **The Activity log** - **Settings › System › Activity** lists every action Row-Bot
  took in chats, workflows, helpers, goals, channels and Proactive: what it was, its
  outcome and who decided (you, the reviewer, Hands-off, your rule or Block). Filter
  by what needed you, what you said no to or what was blocked, export a CSV, or clear
  it. It keeps the card's words or a short summary, never tool results or file
  contents, for 90 days on this computer; deleting a chat deletes its rows. Monitor
  shows today's count.
- **Always allow** - on an approval card, **∞ Always allow…** makes a standing rule for
  a routine action: one app tool's routine change, one exact command in one folder, or
  moving and renaming files in your workspace. Before saving, it shows what it would
  have covered in the last 30 days. Rules apply under Ask and Auto, never in a shared
  chat and never to what only you may approve, and last until you turn them off
  (Settings › System › Activity › Always allow).
- **Allow in this chat** now covers the chat's workflows and helpers too, and skips
  the reviewer.
- **Paid pictures and videos ask first** - a picture or video on an API key that
  charges for each one now goes through your approval level. Under Ask the card says
  roughly what it costs ("About $0.05", from the provider's list price, or "Price
  unknown"); under Auto the reviewer treats a picture you asked for as part of your
  request; Hands-off runs it and Block refuses it. Pictures your plan includes
  (ChatGPT, Grok), free models and local ones never ask.
- **Calendar changes ask first** - creating, changing, moving or deleting an event
  asks under Ask, and one that invites or emails guests is yours alone to approve
  under Auto. The card says what will happen ("Create … and send an invitation to
  …?"), and the log names it ("Create an event").
- **A plainer reviewer** - the Auto reviewer judges what you're asking for now, so a
  limit you set for an earlier request doesn't carry over, and its reason on a card
  describes the action, never "I".
- **A new message retires the old card** - sending a message while an approval waits
  withdraws that card, as Stop does. A card already stuck that way says "This approval
  expired" instead of failing again.

### On Your Phone

Everything here applies on a phone (below 768 px) or a touch screen; the desktop is
unchanged.

- **a tab bar** - Home, Chats, Workflows and Settings are one tap each from a bar
  along the bottom, with what needs you counted on Home. A conversation takes the
  whole screen.
- **menus rise as sheets** - menus, pickers and the + menu open from the bottom edge,
  full width, and close with a swipe down or a tap outside.
- **a roomier composer** - the message gets its own full-width row (more than twice as
  wide while typing); the mic and Talk sit beside + until you type, then Send takes
  their place. One tap on Talk starts talking.
- **approvals in reach** - Deny and Approve are two big buttons; the other choices,
  each explained, are under More choices, and the details sheet can answer too.
- **the work is one tap away** - a chat that made a deck or a code folder shows it in
  its header ("Design" or "Code"), one tap to open.
- **swipe in from the left** to open your conversations.
- **long-press a message** for its actions, including Select text to copy part of it,
  Edit and resend, Fork from here and Save as skill.
- **a tap opens a menu, and only that** - a menu that rises as a sheet opens when you
  lift your finger, so the tap that opens it never chooses whichever item rose under
  it.
- **notes in the composer read in full** - "the main model isn't available, so … will
  answer" and "this model can't see images" wrap instead of being cut off.
- **Settings as a list** - Settings opens on its list of pages; each page has its way
  back.
- **a clearer connect page** - the page a phone opens to connect matches the setup
  page, in light and dark, fits the screen, and says plainly that connecting gives
  full owner access and for how long.
- **smaller things** - no keyboard shortcut hints on touch screens; Home's quick
  starts say Design, Code and Workflow; the search sheet shows every result; Monitor
  fits one column; no duplicate approval notice while Home lists it; the terminal no
  longer loads with every page; Sign out in Devices is an icon button.
- **notifications when Row-Bot waits for you** (opt-in) - a phone that reaches
  Row-Bot over HTTPS (Tailscale, a tunnel or a hosted Row-Bot) can turn on
  Notifications on this device in Settings › Devices & remote access. When an approval
  or a question waits, the notification says what it's about ("Approval needed" and
  the action, or "Row-Bot asked you a question" and the question), and a tap opens that
  chat. On iPhone, add Row-Bot to the Home Screen first. The first time you open
  Row-Bot on a phone, Home asks once whether to turn them on (Turn on or Not now); on
  an iPhone it first explains how to add Row-Bot to the Home Screen.
- **A proper home-screen icon** - the installed app's icon is no longer cropped on
  Android, a long-press on it offers New chat and Home, and the install prompt shows
  what Row-Bot looks like.
- **What notifications send** - notifications are off until you turn them on, for
  each device. Each one is encrypted end to end for that device's browser, so its push
  service passes on only ciphertext. It holds a title and one line (at most 120
  characters, secrets taken out). Turn off **Show details in notifications** (Settings
  › Devices & remote access, on by default, one switch for every device) and each says
  only "Row-Bot is waiting for you". Turning a device's switch off or signing it out
  stops them.

### Work That Carries On

- **No more stopping on "Next I'll…"** - a reply that says what it will do next ("I'll
  reshoot it", "the film isn't finished yet") and then ends, with nothing waiting on
  you, now carries on once by itself ("Carrying on with the next step"). Before it
  does, the chat's own model is asked one yes or no question: did that reply stop
  mid-work? If it can't be asked, only a plain "Next I'll…" carries on. Row-Bot is
  also told that a reply with no step in it ends its turn. It never chains, and a
  message from you comes first.
- **Files it says it saved** - when a reply says it saved a file that isn't there,
  Row-Bot gets one turn to make it or correct the reply ("Checking the files it
  named").
- **A run reports back** - a workflow you run from a chat ("run it once now as a
  preview") reports its outcome back in that chat when it ends, however quick.
- **Approved means it goes on** - approving a background Agent's own action resumes
  its work, instead of leaving it stopped until you say "continue".
- **Browser clicks that land** - a button, link or switch that something lies over is
  pressed with its key when a click can't reach it. Waiting for a slow page lasts up
  to 90 seconds, and waiting no longer counts as being stuck, so a long job isn't
  stopped halfway. When Row-Bot does stop a long run of browser steps, it says how to
  carry on.
- **The shell starts in your workspace** - not your home folder, and Row-Bot is told
  which folder that is. Saving, copying or moving a file says where it landed.
- **Web search without a key** - with no Tavily key, or when Tavily fails or runs out,
  web search uses the keyless search and says so, unless you turned the DuckDuckGo
  tool off.
- **Fewer failed tool calls** - "null" for an optional argument, an object sent as
  text and a long question header no longer fail a call. Several files written at
  once into a new folder are no longer refused at random on Windows.
- **Tools that can run** - a workflow whose profile doesn't delegate is no longer
  offered delegation, and reading X works for any count: with none it uses the
  default, and fewer than X's minimum returns just that many.

### Videos

- **Full screen by default** - a new brand kit puts footage edge to edge, and captions
  appear only when you ask for them. Say how your videos should look ("full screen",
  a voice, a mood) and Row-Bot saves it in the brand kit, so the next video starts
  that way.
- **Files that pass between tools** - a picture or video Row-Bot makes is saved in the
  chat under a name from its prompt ("waves-on-a-beach-at-dusk.mp4"), and that's the
  name every tool finds it by. The video's review sheet opens by name too.
- **Studio work** - when the video tool's look isn't enough, Row-Bot may write its
  own compositor, checking stills of each scene before one full render. Frames it
  takes are saved full size to read small text, and many frames come from one read
  of the video.
- **The right stills** - frames from a video edit are named as they were saved, and
  Row-Bot reads them by their edit, so it never looks at an older edit's frame by
  mistake.
- **Exports that say what happened** - an export in another shape that can't be made
  says why, and the video's summary lists each export.
- **Said right** - narration says "Row Bot" and reads versions as "5 point 3 point 3".
- **A backup look** - when the vision model can't answer (a limit, an outage), your
  backup model checks the picture and says so.
- **Posters in Outputs** - video tiles in a chat's Outputs show a frame of the video.

### Workflows

- **At most once a minute** - a repeating workflow or reminder runs at most once a
  minute: a shorter schedule is refused, and one saved before runs once a minute.
  An interval like 1.5 minutes now keeps its length (half a minute used to fire every
  second). One-off times and timers are unchanged.
- **Off after five failures** - a workflow that starts by itself and fails five runs
  in a row is switched off, with one notice ("… is off") and a line in its "Didn't
  finish" message, so it stops spending model time. **Turn it back on** is in the
  editor, and Run now still works.
- **A late approval still posts** - a post approved after its time is offered again
  on its card to go now, instead of being dropped.
- **Notes that read** - a workflow's notes hold 6,000 characters, in plain sentences.
- **The first daily digest** covers the whole of the day before.
- **New schedules** start in your device's time zone, not the server's, including one
  Row-Bot sets from a chat, and a workflow in another zone shows its next run at that
  zone's time.
- **A Morning brief starter** replaces Daily Operating Brief; a copy you already have
  stays.

### Models

- **Try it free** - first run has a fourth way in, for anyone with no plan or key:
  sign in to OpenRouter (it makes you a free account if you need one) and pick one
  of its free models, one marked Recommended. Before anything is sent, it says what
  to expect: about 50 messages a day, who sees your messages, and that free models
  don't make pictures. When the day's free messages are used up, the chat says when
  they come back and offers Use this computer, Sign in with a plan or Add credits.
  On a hosted Row-Bot it's "No plan? Try it free", under the two plan buttons, and
  later it's **Sign in with OpenRouter** in OpenRouter's provider sheet.
- **Pictures with your ChatGPT plan** - signed in with ChatGPT on a paid plan,
  Row-Bot makes and edits pictures with ChatGPT's own GPT Image 2, with no API key.
  If you haven't chosen an image model, it becomes your Image model when you sign
  in. Images use your plan's limits about 3–5 times faster than messages, and when
  the limit is reached Row-Bot says when it resets. The Free ChatGPT plan makes no
  images.
- **Pictures, smoother** - "make it night" in a later message edits the last
  picture instead of making a new one; a downloaded picture is named from its
  prompt with the right extension (not "result"), live pictures included; and a tool
  you turn on in a chat is used straight away, without asking you to send the request
  again. The Turn on card says where to switch it off again.
- **Lighter requests** - a plain chat now sends about 9,000 tokens of tool
  descriptions with each request instead of about 17,500. Rarely used tools are found
  by name when needed, with the same approvals.
- **Every model in the picker** - the composer's picker lists your models, recent
  ones, then every other model you can choose under its provider, not just the
  starred ones.
- **Ollama models newer than the catalogue** are judged by what Ollama says they can
  do, not by their family's name.
- **Slow first loads are fine** - checking a large Ollama model right after a
  restart no longer says the tool check timed out; the model loads first, then is
  checked (newer Ollama versions load more slowly on Windows with an NVIDIA card).
- **NVIDIA** lists only its current chat models.
- **A rate limit isn't an overflow** - Cerebras' "too many requests" is no longer
  logged as a context overflow.
- **The right model named** - a chat on its own model is no longer told it runs on
  your default.
- **A model that can't answer says why** - pressing Enter on a model that can't use
  tools shows the reason and Choose a model, and your message is kept.
- **Find a provider** offers matches on the other tabs when the open one has none.

### Memory

- **Import your memory** - bring in what ChatGPT, Claude, Gemini, Copilot, Perplexity,
  Grok, DeepSeek, mem0, Letta, Hermes Agent, OpenClaw and Grok Bot remember, or paste
  what any assistant remembers about you. You see a preview of what each memory will
  do before anything is saved, and you can undo the import for 7 days. Nothing leaves
  your computer.
- **Review memory** - Row-Bot goes through everything it remembers and suggests what to
  keep, merge, rewrite or remove, with a reason for each: test data, out-of-date facts,
  repeats, run logs, and your own record split into clear facts. Nothing changes until
  you approve, your memory is backed up first, and you can undo for 30 days. Long
  records, such as workflow logs, are never changed unless you choose to.
- **A long person record becomes a short, current profile** - Review memory turns a
  person record that grew by appending into a short profile: each fact once,
  contradictions settled, each contact detail kept once, and the rest as separate
  memories. You see the split before anything changes.
- **Only what your message is about** - memory now brings up only what your message is
  about. Before, almost every reply got five loosely related memories. Each memory
  shown is a few hundred characters at most, the parts about what you asked first, and
  email addresses and phone numbers stay out of automatic recall.
- **New facts replace old ones** - when you tell Row-Bot something new, it updates or
  replaces what it already remembered instead of piling up contradictions. The old
  version is kept as history.
- **All of a long chat** - Row-Bot now reads all of a long chat for things to remember,
  not just its last part, and saves dates as dates instead of "tomorrow".
- **More of what matters** - memory now also keeps what you learn about the people,
  places and events in your life, and the substance of answers you asked for (a
  recommendation you chose, a place found for you), not only facts about you. It
  reads more of each answer: the start of a long one and the sentences that name a
  person, place, date, amount or choice, leaving code, tables and long lists out. So
  more of a chat goes to the model that extracts memories than before.
- **Only from turns it can trust** - an answer from a turn that read outside content
  (a web page, mail, a file, an attachment, a command's output) isn't read for
  memories. Your own messages always are.
- **Who said what** - in a conversation with another side, such as an imported chat,
  what the other person says about themselves is saved as theirs, never as yours.
- **Dates from the day it was said** - "last Friday" is worked out from the day the
  message was written, with that week's weekdays in front of the model, not from the
  day memories were extracted.
- **Fewer near-duplicates** - a new fact that only repeats a saved one is skipped, a
  fuller one updates it, and recall shows the more specific of two near-identical
  memories.
- **Connections the right way round** - "written by" and "used by" were saved backwards
  before. Linking a memory to "User" or "me" now works the first time.
- **A Dream Cycle that tidies** - each night it merges duplicates and marks outdated
  memories as replaced, keeping the old one. Your memory is backed up before the first
  such night.
- **The wiki vault forgets what you deleted** - unedited backup copies of deleted
  memories go after 30 days, and Delete all removes them. Editing an article brings
  back only its text, names and status.

### Coming From Hermes

- **The import takes effect** - **Settings › Data › Import from another assistant**
  now puts each Hermes (and OpenClaw) item where Row-Bot reads it: the persona as
  Row-Bot's personality, AGENTS.md as an unpinned skill ("Instructions from Hermes"),
  MCP servers added switched off with no secret values copied, and the model and
  custom providers when Row-Bot has them. Before, only skills and keys took effect.
  Anything already set is a conflict you choose to overwrite, with a backup first.
- **Memories and past chats to review** - memories go to Import memories for you to
  check, and past chats are offered, unticked; nothing is saved before you review it.
  A batch waits under **Waiting for you to check** for 7 days, across restarts and
  windows, until you import it or let it go.
- **Found where it lives** - Row-Bot finds Hermes in `~/.hermes`, `%LOCALAPPDATA%\hermes`
  or the folder `HERMES_HOME` names, and reads its chats safely while Hermes runs.
  Cron jobs aren't converted: make a workflow for each one.

### Privacy And Data

- **Only you are you** - on a channel paired to you, someone saying they're somebody
  else gets a friendly answer, and nothing about you or the people you know.
- **A sandbox that can't reach this computer** - with the Developer sandbox's network
  on, a Docker sandbox now reaches the public internet only, through a small gate:
  never this computer, your local network or cloud metadata addresses, so not a
  database or an Ollama running here either. Only HTTP and HTTPS get out (an SSH git
  remote needs an https one), and if the gate can't start the sandbox runs offline and
  says so. The first command after the update rebuilds an existing networked sandbox.
- **A chat database that stays small** - a workflow chat saved its whole history at
  every step, and threads.db could reach tens of gigabytes. Each chat now keeps its
  newest saved states only, and the first start of 5.3.4 gives the space back by
  itself: a chat database of 1 GB or more that's mostly unused space is made small
  before Row-Bot opens it ("Making your chat history smaller (one time)…" in the
  start-up window; about a minute for a 20 GB file), and the old file is removed once
  the copy has passed its check. `row-bot --compact-chats` still does it by hand, with
  Row-Bot quit, keeping the old file beside it as `threads.db.pre-compact`, and says
  how much it gave back. Neither changes anything while Row-Bot or a server still has
  the data folder open. A start beside a long write no longer fails with "database is
  locked".
- **Try it free sends nothing until you sign in** - choosing it only shows what
  happens. Signing in gives Row-Bot a key of your own, saved like a pasted one; then
  your messages go to OpenRouter and the free model's host, and some free hosts may
  keep what you send. The privacy page's list of connections includes it.
- **Download backup in one click**, also away from the computer Row-Bot runs on.
- **One live line** - a step that's running no longer shows "Thinking…" beside it
  after the chat re-reads the turn.

### Faster Over A Long Day

- **Opening a chat never holds the others up** - checking whether a chat's model can
  run no longer makes every other chat wait, so opening a chat on an Ollama model
  that isn't running is quick and the rest of Row-Bot stays responsive.
- **Fewer pauses** - Row-Bot no longer stalls for seconds at a time after running
  for hours: the memory it sets up at start is no longer re-scanned by every clean-up,
  and its log no longer gets a line for every background check.
- **Long answers, light** - streaming a long answer in a long chat uses a fraction of
  the CPU and memory it did, and Row-Bot keeps far less of each stream in memory.
- **Quicker to open** - opening Row-Bot and Settings › Models reads the model list
  again only when something changed, Home fetches Buddy's picture once instead of
  three times, and a picture attached to a chat shows as a small preview, loading in
  full only when you open it.

### Smaller Fixes

- **Notifications in one place** - Settings › Preferences has a Notifications group:
  **Desktop notifications** gets a switch for the first time (a notice and a sound
  when a workflow finishes, a timer goes off or something needs you), and the group
  links to phone notifications and to what Proactive brings up.
- **A refused key says so** - when a provider refuses your API key, Settings › Models
  says **Check key** instead of Connected, and Needs you lists it until the provider
  takes a key again.

- **The Mac app stays in Applications** - moving Row-Bot into Applications copies,
  checks and swaps it in before anything goes to the Trash, and an app that's already
  there is never moved.
- **Everything loads at start on a Mac** - Telegram, MCP and local embeddings no
  longer fail to load now and then at start. A part that didn't load says "didn't load
  · restart Row-Bot" instead of "SDK missing", and is tried again.
- **Quitting cleanly** - on macOS and Linux, quitting waits for Row-Bot to finish its
  own shutdown instead of forcing it after 5 seconds, and a forced quit now also ends
  the sandboxes Row-Bot started. A background server on a Mac no longer stays
  "running" after Stop.
- **Times in your clock** - goal timers, watch cards and timed waits show your
  device's time, so a goal a minute old no longer shows hours when Row-Bot runs in
  another zone, and "your local time" means your device's.
- **Narration and Dictate in the browser on a Mac** use the ffmpeg Row-Bot downloaded.
- **Faster first screen** - what's on screen is read before background checks, and the
  sidebar's list is read once per burst of changes, so cards and pages no longer wait
  behind other reads.
- **Settings › Devices & remote access** counts only devices with a live sign-in and
  leaves out browsers whose temporary sign-in ran out.
- **Renaming Row-Bot** no longer turns Learn new skills back on.
- **Home and New chat** - text typed on Home while New chat opens lands in the new
  chat, and New chat works straight after signing in in the same tab.
- **In the chat** - a wide code block in your message scrolls in its own box; the Open
  panel menu shows only when there's something to open; progress reads "3 of 5 steps".
- **Activity rows** use the same words as chat steps ("Search the web", "Read page").
- **Show Row-Bot how's timer** starts at 0:00, and a research chat saves as a skill on
  the first try.
- **Undo in Review memory** says "undone" once.

### For Hosts

- No change to settings. Buddy animates in the browser; the desktop pet exists only in
  the Windows and macOS apps. Buddy's data folder is no longer served as static files
  under `/_buddy` (looks are read through the API), so nothing should link there. The
  twenty built-in Buddies take about 25 MB, and the image now carries Row-Bot's guides
  (`docs-site/docs`, about 1 MB), which it reads offline.
- A large, mostly unused `threads.db` (1 GB or more, at least half free pages) is
  compacted once when the server starts, before it opens the file, if the volume has
  room for twice the live data; the first start after the update can take a minute or
  two longer. `row-bot --compact-chats` does the same by hand with the server stopped.
  From 5.3.4 the file stops growing. While a server runs on the volume (in
  this container or another), it refuses and changes nothing: every server holds a new
  `data-folder.lock` there while it runs, and a server doesn't start while chats are
  being compacted. `--reset-db`, `--reset-tasks-db` and `--restore-data` refuse the
  same way.
- New core dependency: `py-vapid`, which signs the push notices. Push works only on an
  HTTPS origin. Only after a device turns notifications on does the server make
  outbound HTTPS requests to the browsers' push services (fcm.googleapis.com,
  updates.push.services.mozilla.com, *.push.apple.com, *.notify.windows.com):
  egress-restricted hosts that want push should allow those. Each notice is encrypted
  for its browser, so the push service sees only ciphertext. Three files can appear in
  the data volume, `push_vapid_key.pem`, `push_subscriptions.json` and
  `push_settings.json`; back them up with the rest.
- Proactive Row-Bot is on at Quiet on every install, hosted ones too. It reads only
  apps a person connected, through their existing sign-ins, sends short summaries of
  changes to the main model, and runs the Morning brief workflow and read-only
  preparation on the person's models. It keeps `proactive.db` and `proactive.json` in
  the data folder. Desktop activity is read only by the Windows and macOS apps. A
  person turns it off in Settings › Proactive.
- The Activity log is `activity.db` in the data folder (90 days, at most 200,000 rows).
  Checklist ticks and chosen reply buttons are kept beside each chat in `thread_ui/`.
- Repeating workflows run at most once a minute: a shorter schedule is refused
  (`task_schedule_too_often`, HTTP 422), and one saved before runs once a minute.
- With no Tavily key, or when Tavily fails, web search uses the DuckDuckGo tool's
  keyless search instead (unless that tool is off), so egress-restricted hosts that
  allow only Tavily will see those searches fail.
- Run on this computer downloads (github.com, objects.githubusercontent.com,
  release-assets.githubusercontent.com, huggingface.co, *.hf.co) happen only after a
  person presses Download, and installing works only from the desktop app on the
  machine Row-Bot runs on, so a hosted Row-Bot doesn't download one from a browser.
  Setup's On this computer page probes the server's own 127.0.0.1 on ports 11434,
  1234, 8000, 8080 and 8081 when it opens. Backups leave `local_models` out.
- Where Row-Bot drives Docker for the Developer sandbox with its network on, each code
  folder gets an internal network (`row-bot-net-…`) and a gate container
  (`row-bot-egress-…`) run from the default sandbox image
  (`nikolaik/python-nodejs:python3.11-nodejs20`); without that image the sandbox runs
  with no network.
- Try it free signs in to OpenRouter through the server's public HTTPS address
  (`/api/v1/settings/providers/openrouter/sign-in/callback`, which needs no session
  and accepts only a waiting sign-in's one-time state). Without exactly one public
  HTTPS origin, a hosted Row-Bot says to use an OpenRouter key instead. Once chosen,
  the server talks to openrouter.ai like any OpenRouter key. Pictures with a ChatGPT
  plan use the same chatgpt.com address as ChatGPT chat.
- Import memory stages uploads in a `memory_import/` folder in the data folder
  (backups leave it out). An upload can be up to 8 GB a file, so the disk needs room
  for what a person imports. A batch staged from Settings › Data now stays there up
  to 7 days, until it's imported or let go.

---

## v5.3.3 - Row-Bot In Your Browser, Every Model In One Place

Row-Bot 5.3.3 runs in your browser, in your own Railway account, with nothing to
install. Settings brings providers and models onto one page, adds twelve API
providers and three model servers, and lets images and video come from far more
providers. Apps search puts the app you meant first. From 5.3.2 it arrives
through background updates.

### Row-Bot In Your Browser

- **Run in your browser** - on row-bot.ai, Continue with Railway signs you in to
  Railway and creates your own Row-Bot in your own Railway account in a few
  minutes. It opens already signed in: no address or setup code to find. Railway
  bills you directly, usually $5-10 a month.
- **Nothing kept on the way** - Railway's sign-in goes straight to Railway. The
  page's calls to Railway pass through a small relay that can only create a
  Row-Bot, never delete or change anything else, and keeps no logs, no tokens
  and no addresses.
- **In Railway's words** - on Railway, Row-Bot's pages link straight to your
  service's settings, variables and usage. Settings › Updates says your
  automatic updates install new versions, and the Data page says Railway backs
  up volumes only on its Pro plan, so Download backup comes first.
- **Fits a small server** - below 4 GB, local speech-to-text is marked "Needs a
  4 GB server", and Row-Bot's browser closes ten minutes after its last use. If
  the server runs out of memory, Home and System Monitor say so, with how to
  resize it.
- **The deploy template** works too, and so does any host that runs the image.

### Models

- **One Models page** - Settings › Providers and Models are now one page: your
  defaults (Main model, Vision, Image, Video), your models, and every connected
  provider, with what each model can do.
- **Stars** - a star is the one way to put a model in your lists. Every picker
  shows your starred models that can do its job. On first start, your
  favourites and pinned models become stars, and the old files are kept beside
  the new ones (`.pre-5.3.3.json`).
- **Twelve more API providers** - DeepSeek, Mistral, Groq, Kimi (Moonshot), Z.AI
  (GLM), Qwen (Alibaba Cloud), Together AI, Fireworks AI, Cerebras, Hugging Face,
  NVIDIA NIM and Vercel AI Gateway.
- **Model servers on this computer** - Add a provider › On this computer offers
  LM Studio, vLLM and llama.cpp.
- **A picker that finds anything** - search every connected model as you type.
  Your starred and recent models come first, the rest wait under Browse by
  provider, and a model several providers offer shows once, with a +N routes
  chip to choose another. Connect or Reconnect opens that provider in
  Settings › Models.
- **First run** lists every provider that takes an API key.
- **A backup model** - choose one in Settings › Models › Defaults (off until you
  do). When your main model can't answer (its server isn't running, it timed out,
  hit a rate limit, ran out of credit or lost its sign-in), the backup finishes
  the turn, and the chat says which model answered. It never steps in when you
  press Stop or when the request itself was the problem, and an incognito chat
  never goes to a cloud backup. Chats, channels and workflows all use it.
- **Thinking remembered** - the Thinking level you choose for a model is where
  new chats with it start. Chats you already have keep their own.
- **New models know what they can do** - where a provider's own list doesn't
  say, Row-Bot fills in context size, tools, vision and output kind from
  models.dev's open catalogue. It's fetched at most hourly when model lists
  refresh, with only the request sent; when that fails, the copy shipped with
  the release is used. Settings › System › Privacy lists it.
- **Claude Code stays up to date** - while your Claude plan is set up, Row-Bot
  checks Anthropic about once a day for a newer Claude Code and installs it,
  checked against Anthropic's checksum, while Claude isn't answering. Claude's
  model list is then read again, so new models (such as Sonnet 5.5 and Haiku
  5.5) appear without pressing Update Claude Code. A failed update keeps the
  version you have and tries again the next day; Claude Code's own updater
  stays off. Settings › System › Privacy and the privacy page list the check.
- **Use another Claude account** - when your Claude plan is connected, the
  two-arrows button in its sheet switches Row-Bot to another Claude account. It
  asks first, because Claude Code keeps one sign-in on your computer: this signs
  it out everywhere there, `claude` in a terminal included. Claude Code signs
  itself out with its own command, Claude's own sign-in opens for the other
  account, and the model picker then shows that account's models. Row-Bot never
  sees either sign-in.
- **The right plan name** - the Claude sheet names the plan Claude Code's own
  session runs on. Before, it could show an older plan of the same Claude
  account (Claude Max after a switch to Ultra), because `claude auth status`
  still named it. After a sign-in the plan is right at once.

### Images And Video

- **From more providers** - image and video tools also work with OpenRouter
  (images, edits and video), Vercel AI Gateway (images), Together AI (images and
  video), Requesty (images), Qwen (Alibaba Cloud), Atlas Cloud, MiniMax and Z.AI.
  MiniMax's and Z.AI's model lists leave out their image and video models, so
  Row-Bot adds the ones their docs name. Together AI video asks each model for a
  resolution and aspect ratio, so models that take only their own frame sizes,
  such as Seedance 1.0 Lite, work.
- **Models from each provider's own list** - a retired model no longer lingers.
  OpenAI retired gpt-image-1 on 23 Oct and retires gpt-image-1-mini and
  gpt-image-1.5 on 1 Dec. A saved model the provider no longer lists says so in
  Settings › Models.
- **Settings that fit the model** - OpenRouter image and video models get the
  length, size and aspect ratio nearest the one asked for, of those OpenRouter
  lists for each model.
- **Outputs** - a chat's Outputs are a grid of thumbnails, newest first, each
  labelled with the start of the prompt that made it (the whole prompt on
  hover). Click opens it full size; ⋯ shows it in the chat, saves it to the
  workspace or uses it in code or a design.
- **Videos after a reload** - a chat shows the videos it made, with the newest
  in full and earlier versions folded under one row, live and after a reload.
- **Every file in a chat has its own name** - five generated videos are
  `generated-video.mp4`, `generated-video-2.mp4` and so on, so the video editor
  can open each one. In older chats, files that share a name are told apart the
  same way, newest first.

### Apps Search

- **The app you meant, first** - a Best match, then four more good ones, then
  the rest folded under Official, Reviewed by Row-Bot, Built in and Community.
  When nothing official or reviewed matches, it says so.
- **Words, not fragments** - "reddit" no longer finds "subreddit".
- **One card per app** - the same server listed in several places shows once.
- **Labels and stars** - each card says who stands behind it and how
  well-kept it is (★ 1.2k · active), from data shipped with the release.
- **Filters** - kind, Official & reviewed only, where it runs and No sign-in;
  on a phone, in one Filters sheet.

### Fixes

- **Security: tool settings that can't be read keep tools off** - if
  `tools_config.json` was cut short or locked, tools you'd switched off came
  back on and the shell's blocked-commands list emptied. Now tools stay as they
  were, or off at start-up, and Settings says so and offers Start from defaults,
  which keeps the unreadable file and your workspace folder. If Row-Bot started
  with the file already unreadable, it can't tell your folder, so it says the
  workspace goes back to Documents › Row-Bot, before and after. Reported
  privately; advisory GHSA-68j6-243q-h2hp (low).
- **A long chat that starts with generated media opens again** instead of
  showing "Connection interrupted".
- **Saving is one way everywhere** - every Download and Export asks where to
  save, then offers Show in folder. The notice names the file you chose, and a
  chat exports under its own title.
- **Web pages read cleanly** - reading a page gives its main text as Markdown,
  with headings, lists, tables and full links, and without menus, sidebars or
  cookie banners. It's done on your computer; nothing goes to a reading service.
- **Phones stay signed in** - a phone that connected before 5.3.2 kept an old
  cookie its browser left out when Row-Bot was opened from the home screen.
  Each session check now renews the cookie (never the session's length).
- **Ollama's models show** after Claude Code is signed in on the same computer.
- **llama.cpp** suggests port 8081 when Row-Bot itself is on 8080.
- **Model servers on this computer** - LM Studio, vLLM and llama.cpp save on
  the first try and are checked as they're added, so their models are ready to
  use. A server's models count as ready only once its check passed, and when a
  model can't answer, the chat box says why.
- **Your Claude plan lasts much longer** - every model call in a turn started
  a new Claude Code that sent the whole conversation again, and Anthropic's
  prompt cache stored it again each time instead of reading it back, so a long
  agent turn used up a 5-hour limit in under an hour. Now one Claude Code
  stays with the turn: Row-Bot still runs every tool through its own approval
  check and hands Claude Code the result, and the conversation is read from
  the cache.
- **Your Claude plan's full context** - Row-Bot sized Claude plan models by
  their names, so with Claude Code 2.1.322 Opus, Sonnet and Haiku 5.5 read as
  200K although Claude Code runs them at 1M, and a long chat was refused before
  it reached Claude. Row-Bot now uses the context Claude Code reports with each
  reply, and Claude's own sizes before the first one. The models are always the
  ones your plan's Claude Code lists, and Row-Bot now keeps Claude Code up to
  date, so newer ones appear.
- **No more chats refused on a guessed size** - where nothing said how much a
  model reads (Requesty, Atlas Cloud, Ollama Cloud, Grok sign-in, DeepSeek,
  Z.AI and other providers' newer models), Row-Bot assumed 32K to 200K and could
  refuse a long chat with a 1M model itself. It now finds each model in
  models.dev's catalogue (Requesty's and Grok's models included), and when
  nothing knows a model's size it still tidies long chats but lets the provider
  decide instead of refusing.
- **Videos in order** - while Row-Bot makes videos, each step's words, its
  activity and the video it made show in the order they happened, with the
  newest step at the bottom, live and after a reload.
- **A new workflow runs on the first click** after it's saved.
- **Wikipedia reads again** - Row-Bot's page reader names itself
  (`Row-Bot/5.3.3`) instead of posing as a browser, as Wikipedia asks.
- **Settings switches** show what's saved when it changes elsewhere, such as
  after Start from defaults.
- **Workflow chats** move up the sidebar only when something new shows in them;
  a run that didn't finish says why.
- **Selecting workflows** shows a checkbox in each row, and Select all.
- **X replies** - X allows a reply or quote from its API only when the post's
  author mentioned or quoted you. Row-Bot now checks before asking you, and
  otherwise gives you the draft and the link to post it on X yourself.
- **Security and conduct reports** go to syd@row-bot.ai.
- **A failed reply says why** - instead of only "The response was
  interrupted", the chat shows the reason, such as running out of credits or
  the provider's own words, and keeps it after a reload.
- **Gemini answers again** on Google's own API and through gateways such as
  Vercel: a few tools offered an empty choice, which Gemini refuses.
- **Images and video work with keys saved in the new provider panel** (Qwen,
  Together, Vercel and the others).
- **Model lists keep themselves current again** - as before 5.0, about a minute
  after start-up and then every six hours, a list older than six hours is read
  again from your connected providers (their model lists only: no prompt, no
  tokens). With no cloud provider connected nothing is contacted. Connecting a
  provider or Refresh under Settings › Models › Catalog still updates at once.
- **OpenRouter's image and video lists** offer only the models its image and
  video services take, so Auto Router and its kin stay in the chat list.
- **Thinking controls for more models** - a model that reasons gets a thinking
  control on Groq, Cerebras, Fireworks, Together, Hugging Face, Vercel, NVIDIA,
  Z.AI, DeepSeek, Kimi and Qwen, and on newer OpenAI, Anthropic and Google
  models.
- **Mistral's thinking** goes to the thinking panel instead of showing as raw
  text in the answer. **Cerebras** answers: it gets Row-Bot's instructions as
  one message, as its models need.
- **Cleaner model lists** - one model from several providers shows once with
  its other routes (one per provider), Mistral no longer repeats a model per
  alias, Qwen's image makers stay out of the chat list, Fireworks models read by
  name, and a model the catalogue lists without tools says Chat only.
- **No more "Part of Row-Bot isn't responding" after tidying up** - ten
  minutes after start-up and every six hours, Row-Bot tidies old chat history.
  With a large chat history it also rewrote the whole chats database, which
  stalled every chat for a minute or more. Now it never rewrites a large one
  while Row-Bot runs (the space is reused anyway), tidies in small steps, and
  reading your chats never waits on it. Old chat history is now trimmed every
  hour even while workflows keep Row-Bot busy, so a long workflow chat no
  longer grows the chats database by gigabytes between tidy-ups.
- **Smaller fixes** - a bold link in an answer stays a link; reading a short
  page no longer sends the model to the browser; Show in folder finds a file
  whose path has a space; exports skip empty steps and say where an image was
  made; a workflow's notice says what went out; outputs are named after their
  subject; the API-key sheet keeps the provider's name and has icons on its
  buttons.

### For Hosts

- **Railway** - Row-Bot knows Railway as a host (`ROW_BOT_HOSTED_BY=railway`).
  Its pages use Railway's words and, with the IDs Railway gives every service
  (`RAILWAY_PROJECT_ID`, `RAILWAY_SERVICE_ID`, `RAILWAY_ENVIRONMENT_ID`, each
  checked as a UUID), link the service's own Settings and Variables and the
  workspace's Usage. Started as root (`RAILWAY_RUN_UID=0`), the image hands
  `/data` to uid 10001 once and drops to it for good. Row-Bot's template and
  its Railway page set 8 GB / 8 vCPU (the Hobby plan's ceiling, billed by use),
  nightly automatic updates (Overnight, 02:00-06:00 UTC), `PORT=8080` and no
  health check: Railway's probe gets a 400 and the deploy hangs.
  `deploy/railway/README.md` has the definition.
- **Visitor address on Railway** - from a trusted proxy, Row-Bot accepts
  `X-Real-IP` beside `X-Forwarded-For`, and on Railway takes the visitor from
  `X-Real-IP`, since Railway's `X-Forwarded-For` ends with its edge's own
  address. On Railway set `ROW_BOT_TRUSTED_PROXY_CIDRS=100.64.0.0/10`. Other
  hosts are unchanged.
- **Health checks from inside the container** - a check from a loopback
  address with no `Forwarded` or `X-Forwarded-*` header now passes whatever
  host names Row-Bot allows. A check through a proxy, or from another
  computer, still needs a host name Row-Bot knows.
- **Container logs on stdout** - In the container, Row-Bot's console output
  goes to stdout and warnings and errors to stderr; the setup code and its
  sign-in link are on stdout. Log views that colour stderr no longer show
  every line as an error.
- **A sign-in link beside the setup code** - while nobody owns a server and
  `ROW_BOT_PUBLIC_URL` is set, the start-up output adds `Open this link to
  sign in: https://<address>/setup#code=<code>`. Like the code, it's only in
  the console, never in Row-Bot's log files, and never printed once someone
  owns the server or for a recovery code. The code now appears twice at the
  first start (its line and the link).
- **`/setup#code=...`** - opening the setup page with the code in its fragment
  signs in with one click, with the same checks, refusals and pauses; the page
  clears the fragment at once, and the fragment never reaches the server.
- **Updates in the host's words** - with `ROW_BOT_HOSTED_BY` set, Settings ›
  Updates says who installs new versions: PikaPods installs each one, and on
  Railway the owner's automatic updates do, with a link to the service's
  settings.
- **Memory on a small server** - Row-Bot reads the container's limit (cgroup
  `memory.max`) and keeps, in `/data`, the highest working set it has seen.
  Nothing is turned off: below 3.5 GB, Settings › Voice marks local
  speech-to-text "Needs a 4 GB server" and asks before it's chosen, and
  Row-Bot's browser closes ten minutes after its last use. If Row-Bot
  restarts because the server ran out of memory, Home and System Monitor say
  so, with the server's size and how to resize it in the host, until the
  owner dismisses it.
- **Memory in the host's unit** - a limit set in decimal GB (Railway's
  8,000,000,000 bytes) shows as 8 GB, and Docker's `--memory 4g` as 4 GB.
- **Backups on Railway** - Railway backs up volumes only on its Pro plan.
  Row-Bot's Data page says so on Railway; on any hosted Row-Bot, Download
  backup is the main action, and Back up now says its copy stays on the server.
- No new required setting. The recommended size for a pod stays 4 GB. The
  hosting smoke's memory high-water mark is about 0.5 GB on amd64 and arm64.

---

## v5.3.2 - Videos That Look And Sound Right, A Calmer App

Row-Bot 5.3.2 makes its videos look like a studio made them and never lets a
silent one slip out, asks you less for the things you clearly asked for, and
makes Home and Settings calmer. It comes from a week of using Row-Bot like you
would, on Windows and a Mac, with ChatGPT and a model on this computer. From
5.3.1 it arrives through background updates.

### Videos

- **Made like a studio** - a camera that follows what's done, the page framed
  on your brand's backdrop, titles as lit slides and lower thirds, captions a
  phrase at a time, and a review sheet Row-Bot checks before it says it's done.
- **Recordings are 1920x1080** and fill the frame: the page keeps one 16:9 size
  while it records, whatever the Browser pane does.
- **Every shape, full size** - phone (9:16) and square cuts show wide footage
  whole instead of cutting words.
- **Voice and timing** - each scene lasts until its line is said; a voice is
  never slowed to fill time; several lines voiced at once no longer fail.
- **A video with no sound says so** - in Row-Bot's own result, on the X card
  you approve and in Home's scheduled posts. A cut made only from a screen
  recording has no sound; a video for people to watch is made with a voice.
- **Checks catch waits** - a recorded stretch where nothing happens after the
  line is said ("Thinking...", a page loading) needs attention before it's done.
- **Long captions** show phrase by phrase instead of being cut short.
- **One ask** for Row-Bot's two downloads a narrated video needs (ffmpeg and
  its voice), no leftover speed badge, numbers that read as numbers, and file
  names that keep their apostrophes.
- **Check before it posts** - a post's pictures and videos open full size from
  its card and from Home's scheduled posts, in a viewer that fills the window.

### Browser And Sandboxes

- **Paste in the Browser pane** reaches the page as its own paste (sign-in code
  boxes fill), and the pane's menu has Paste into the page.
- **Page sizes** - a desktop page is a desktop window, whatever the pane's width.
- **Row-Bot's own browser** - offered when you have no Chrome or Edge, with its
  real size; on a Mac it never asks to send you notifications.
- **Sandboxes** - Row-Bot reuses a signed-in sandbox instead of making another,
  Reset keeps its sign-in, one made from a chat on a local model uses that model,
  it starts at your chat's approval level, and a new one opens signed in. The
  shop has a customer inbox to answer.

### Approvals That Fit The Request

- **Auto judges the step** - a step that only reads or checks something the
  request needs runs; the reviewer reads the message you just sent.
- **Read-only commands** - Get-Process, Import-Csv and property filters run
  without asking, and on Block.
- **Installing software asks you** - winget, Homebrew, apt and the like always
  come to you, even on Auto.
- **After a no** - the reply says what Row-Bot had already found and what it
  didn't do.
- **New chats and workflows start on Auto**, or the level you last chose.

### A Calmer App

- **Home** - setup is optional ("Explore"), Monitor says "Everything's working"
  in one line, Needs you shows only when something does, and workflow rows say
  each thing once.
- **Settings** - one theme control, quiet empty states, Import on request,
  backups that skip a running chat's pieces, and Restore opens your Backups.
- **ChatGPT sign-in** - one status line, nothing to press while Row-Bot checks,
  and an expired code frees sign-in for a new one.
- **Setup** lists the strongest model that fits your computer first.
- **Library and Home fit a phone**, and Home's tabs show they scroll.
- **Skills** - a plain note suggests no skill, and a skill that's on says so.
- **Mac** - the menu bar has Edit and Window menus.

### Fixes

- **Big files** - attachments up to 200 MB attach, open and save, recordings
  included, and Download saves in the desktop app.
- **Voice memos** transcribe without ffmpeg; the speech model is asked for once.
- **Long tasks on local models** finish instead of stopping halfway.
- **A chat opened mid-run** shows each step once.
- **After a restart** - a turn that stopped offers Resume, and a message the
  turn already read no longer waits for good.
- **One-off workflows** run at their time, keep no notes, and "in 2 minutes"
  counts down.
- **Pages that limit readers** - Row-Bot waits and tries once more, or says the
  site refused.
- **Windows sign-ins** save again when Credential Manager is full.
- **127.0.0.1** from this computer always reaches Row-Bot.
- **Phones stay connected** - a phone opening Row-Bot from its home screen or
  another app no longer asks you to connect again after a day; its connection
  lasts its full 30 days.
- **From your phone** - Setup says to install Ollama on Row-Bot's computer
  instead of offering a download for the phone.
- **Your own model server** - a new guide, Use Your Own Model Server, for
  connecting your own Ollama or vLLM server.
- **One chat, one job** - Row-Bot starts another conversation only when you ask.

### For Hosts

- **Setup code** - a Row-Bot server nobody owns yet prints "Row-Bot setup code:
  …" in its log at every start; open its address and enter it. Set
  `ROW_BOT_SETUP_CODE` (12 to 64 letters or digits) to choose your own.
  Changing it and restarting lets one browser back in and signs out the others.
  On a server, `/connect` without an invitation opens this setup page;
  `row-bot access invite` still works.
- **Secret-store key** - `ROW_BOT_SECRET_STORE_KEY` (64 hex characters) hands
  Row-Bot its key, taken out of its environment at start. Compose's key file
  still works. A container with neither makes its own key on the data volume,
  left out of Row-Bot's backups.
- **A wrong or missing key stops the start** - if the key doesn't open the
  saved secrets, or saved secrets have no key, Row-Bot stops and says what to
  do. Nothing is deleted.
- **An exact `ROW_BOT_ALLOWED_HOSTS`** - Row-Bot's own start-up check and the
  image's health check now pass when the list holds only the public host, as
  the VPS Compose file asks; `127.0.0.1` no longer needs to be in it.
- **Kept private** - on Linux, other programs of the same user can't read
  Row-Bot's environment, and the image's health check runs with an empty one,
  so neither shows the key or the setup code.
- **Sizes** - Hosting Row-Bot now lists them: 4 GB memory, 2 cores and 10 GB
  disk recommended; 2 GB is the minimum without local speech-to-text.
- **New pages** - Operations › Hosting Row-Bot and Privacy And Safety › What
  Your Host Can See.
- No breaking change for Compose setups.

### Upgrade Notes

- **From 5.3.1, in the background** - Row-Bot downloads 5.3.2 and says Restart
  to update.
- **Installing software asks** - a workflow on Auto that installs software
  with winget, Homebrew or apt now waits for you to approve it.
- **Scheduled posts** - check Home › Review: a scheduled video with no sound now
  says so.
- **Servers** - a Row-Bot server nobody has claimed asks for its setup code in
  the browser, and a missing or wrong secret-store key stops the start (see For
  Hosts).

---

## v5.3.1 - Real Work, Video, Linked Conversations & Waits

Row-Bot 5.3.1 is about getting real work done. It follows the approval level you
chose, with far fewer refusals. It can make and edit videos and talk to its
other conversations. A chat or workflow can wait for something without using
your plan, and Row-Bot tells you what it's doing as it works. From 5.3.0 it
arrives through background updates: Settings › Updates offers **Restart now**.
Read **Upgrade Notes** below before upgrading.

### New Since The Beta

- **Weekday schedules run on weekdays** - a workflow set to "1-5" runs Monday
  to Friday, as in standard cron, and its label and next run say so.
- **"Check back in 10 minutes"** waits in the chat instead of making a
  one-time workflow, and a one-time run keeps its answer after it goes.
- **Updates** - switching the channel or finishing a check no longer makes Check
  now fail with "Update status changed".
- **Linked conversations** - a message from another chat says where it came
  from, and a chat waiting on that chat answers once.
- **The Browser pane opens by itself** when Row-Bot starts using the browser in
  the chat you're looking at; a `file://` address gets a plain answer.
- **A provider you connect later** lists its ready models in the pickers.
- **Read-only pipelines** - a listing piped into a sort, a pick or a count runs
  without asking; a command that needs ffmpeg offers Row-Bot's own.
- **Library › Media** keeps pictures and videos sent from the workspace, and a
  video from the turn in flight opens in the Video panel.
- **Narrated videos** - each scene says its own line when the title has a
  version number in it; a video can be narrated as a whole, shown on the
  timeline; and its checks catch long quiet gaps and pictures held too long.
- **Video Download** saves the video in the desktop app, and turning a video's
  own sound off works.
- **Sandboxes** - one without a model shows under Needs you, and Settings ›
  Data › Sandboxes is easy to find.
- **Clearer cards and Home** - an approval for one value names it, and Home says
  what it's waiting for instead of "All quiet".

### One Safety Rule That Fits Real Work

- **Your approval level decides** - every action follows the level you chose:
  Block, Ask, Auto or Hands-off. Row-Bot still refuses, at any level, to touch
  secrets and passwords, approve its own cards or raise its own level, wipe a
  drive, or go past a platform's limits.
- **Files and folders outside the workspace** - reading or changing them asks
  with a clear card instead of being refused, and the shell can use Row-Bot's
  own ffmpeg. Approve "for this chat" as well as "for this turn", for any tool.
- **Your network** - addresses on your LAN, Tailscale or intranet open in the
  browser and `read_url` once you allow them for the chat; workspace `file://`
  pages open too.
- **Computer use in workflows and helpers**, with the Stop bar on screen; typing
  into a terminal goes through the command check instead of being refused.
- **Bigger files** - long dictation, 150 MB Outlook attachments, larger uploads,
  downloads and PDFs, and up to 20 background processes per chat.
- **Apps, skills and plugins** - MCP tools that change things are on, gated by
  your level; skills can be updated; a plugin may run programs when it says so
  on its install card.
- **Auto does what you asked** - the reviewer approves a send that clearly
  matches your request. Money, posts in your name and permission changes still
  come to you.
- **Safer at home** - a request to Row-Bot's port from this computer no longer
  counts as you unless it comes from the app, the launcher or a signed-in
  session. Row-Bot's browser and child processes can never approve anything.

### Video In Row-Bot

- **Library › Media** - every picture, video and sound Row-Bot made or you
  added, with search and tags.
- **The Video panel** - a video as scenes on a timeline, with versions and a
  live preview of edits.
- **Every shape** - one video as wide, tall, square or a GIF. Square and tall
  cuts follow the pointer, and captions fit each shape.
- **A brand kit** - one look for every video.
- **Recording** - full size, with a drawn pointer, paced steps and beats.
- **Voice, music and checks** - Row-Bot's own voice (one download, asked once),
  original music, transcripts, a narrated mix, and checks before it says a
  video is done.
- **Sandboxes** - a second Row-Bot on made-up data, for demos and trials, with
  its own workspace. Its cards name it and say nothing leaves this computer; a
  sandbox left behind by a crash is ended.

### Conversations That Work Together

- **Linked conversations** - a chat can start another, propose one, send it a
  message and hear back. A note can go without asking for a reply, or wait for
  a workflow's next run.
- **Wait and come back** - a chat or workflow can wait without using your plan
  for a background process to finish, a check (a command or a page) to pass, a
  time, or another conversation to finish. Then it carries on with "Checked
  back: …". The chat shows one "Waiting for …" row with Stop, and Home lists
  waits under Needs you.
- **Row-Bot reads what you send while it works** at its next step, instead of
  after the whole reply.
- **Row-Bot says what it's doing** - a short line as it works through tools,
  in chats and workflow runs.
- **Conversation details** show Waiting, Running, Workflow and Linked
  conversations.

### Workflows

- **Workflows are scheduled chats** - one conversation each, written as
  messages, with no steps, tool lists or step limit. Long runs ask "Keep going?"
  after 1,000 rounds.
- **What a chat has** - skills, their own details and notes, a time zone, and
  helpers they can hand work to. Reach a workflow by its name.
- **After a denial** - a denied action ends only that action; the run says what
  it made, what's left, and remembers it.
- **Guides that say how** - the workflow guide covers review slots, waiting
  instead of hourly checks, and least access.

### X And Growth

- **Home › Review** - posts with a time wait there together in time slots;
  edit a scheduled post's text or drop a picture before it goes. A post that
  didn't go out stays in Review with the reason and what to do.
- **Pictures and video on X** - posted through X's upload. A picture can come
  from Library › Media or a chat file, and each screenshot has its own name.
- **Numbers** - X post numbers and totals, and Google Analytics through Apps.
- **Post limits and Edit** on X's cards; adding another account signs in again
  instead of failing.

### Fixes And Polish

- **An open page no longer keeps Row-Bot busy** - it used to hold a write lock
  on every read.
- **A local page rides out a network drop** - a Row-Bot page on this computer
  stays connected, with your draft, when Wi-Fi drops.
- **Ready, not Idle** - Buddy says Ready after a turn, with a quieter sidebar
  card; no toast repeats the waiting line.
- **The chats list follows activity**, and "Row-Bot sent you …" shows at once.
- **One shared browser** - no Take control or Give back; Row-Bot asks with a
  question when it needs you.
- **Local models** - recover from broken or dropped tool calls, and Stop ends a
  local reply that streams nothing.
- **Tool search** finds tools by their word forms.
- **Skills** - a skill dropped into your skills folder is used without a
  restart; a skill drafted in chat can be saved; applying a proposal asks with
  the approval card. The self-improvement filter matches whole words only.
- **Copy over plain HTTP** - Copy works when Row-Bot is opened at a LAN address
  without HTTPS.
- **Long-open approval cards** - an answer to a card left open for a while still
  goes through.
- **Smaller fixes** - the details card on wide windows, a page's script errors
  named with their line, clearer data-folder hints, and access renewal only
  when it's due.
- **Libraries with security fixes** - filelock, brotli, fpdf2, langgraph,
  hydra-core, msgpack and the client's and docs site's build tools.

### Upgrade Notes

- **From 5.3.0 or the beta, in the background** - Row-Bot downloads 5.3.1 and
  says Restart to update.
- **Weekday schedules** - a workflow whose cron schedule names days by number
  ran a day late before ("1-5" ran Tuesday to Saturday). It now runs on the
  standard days; check any workflow you shifted to make up for it.
- **X: sign in once more** - posting pictures and video needs X's media access.
  Row-Bot asks you to reconnect each X account once, before its next post.
- **Fewer refusals** - actions that used to be refused now follow your approval
  level. Under Hands-off they run without asking. Check the level of any chat
  or workflow you set to Hands-off.
- **Scripts that call Row-Bot's port** - a request from this computer now needs
  the app's sign-in like any other device.

---

## v5.3.1-beta.1 - The First 5.3.1 Beta

The first 5.3.1 beta, delivered through 5.3.0's background updates on the Beta
channel. Everything in it is in v5.3.1 above.

---

## v5.3.0 - A Browser In The App, Pages, Outlook & Reviewed Approvals

Row-Bot 5.3 puts its browser inside the app and rebuilds computer use. Row-Bot
can make pages you work in beside the chat, ask you questions with options, and
connect Outlook and several X accounts. Chats can be incognito, background work
shows up at once, Auto approvals are reviewed and a new Hands-off level asks
nothing. Row-Bot can run servers and long jobs in the background, edit video,
send you files and work on code from any of your devices. Claude works with your
Claude plan again, through your own Claude Code. From 5.2.1 it arrives through
background updates: Settings › Updates offers **Restart now**. Read **Upgrade
Notes** below before upgrading.

### New Since The Beta

- **Row-Bot uses what it can do, without being asked** - you no longer have to
  name a feature:
  - a plan, checklist, comparison or numbers to track becomes a page;
  - a choice only you can make comes as a question card;
  - research on several things goes to helpers;
  - a file server or watcher starts in the background, in your workspace;
  - "keep me on track" gets a plan and a weekly check-in.
- **Faster first replies, less of your plan used** - a new chat sends about 40%
  less to the model before your first message. Tool guides and rarely used
  tools are read when needed, not sent every time. With a ChatGPT plan, the
  shared start of each new chat is now found in the provider's cache, about 95%
  of a new chat's first request.
- **Always ask me in workflows** - a workflow step set to Always ask me now
  stops for your answer, where it used to fail. Its card says what runs, such
  as "Run shell command: mkdir reports".
- **Local models** - when a local model writes a tool call its runtime can't
  read, Row-Bot asks it once more instead of stopping with "The response was
  interrupted". First run suggests the most capable models you have installed,
  and never an "abliterated" or "uncensored" one. qwen3.8 is recognised as a
  model that uses tools.
- **A Mac installer that shows the way** - the DMG opens on a window that says
  "Drag Row-Bot to Applications", with an arrow.
- **Fixes from beta testing:**
  - "Add and process" in Documents no longer stops at "The documents list
    changed";
  - signing in to a provider refreshes its models;
  - a refused sign-in no longer leaves its dialog stuck;
  - every memory write in an incognito chat, including a helper's, asks you
    with its own card;
  - a Mac app whose keychain asks for permission at start no longer freezes;
  - logging "5k in 31 minutes" records the minutes.
- **Polish from beta feedback:**
  - clearer approval wording, with tool errors in plain words;
  - no internal tags or "(Source: Internal Knowledge)" in replies;
  - favourites shown in every model picker;
  - helper chats kept out of the Library;
  - the conversation details card laid out properly at narrower windows;
  - an easier-to-find Browser pane;
  - named workflow controls.

### Row-Bot's Browser And Computer Use

- **The browser is inside the app** - a Browser pane beside the chat shows the
  page live as Row-Bot works, with tabs, an address bar, Back, Forward, Reload,
  Take control / Give back and Stop. Pop it out to its own window, or use it full
  screen on a phone. It works from any signed-in device.
- **Sign in once** - Row-Bot's browser keeps you signed in to sites across
  restarts. When a page asks for a password, code or card number, the pane says
  "Sign in here" and you type it; Row-Bot never does. Settings › System ›
  Browser and computer use lists the sites you're signed in to, with Sign out.
- **Normal sites just work** - sign-in pages with redirects, embedded sign-in
  frames, pop-ups, uploads, downloads and slow pages.
- **Asks at the right moments** - Row-Bot asks before paying, buying, booking
  with a charge, sending, posting, deleting, changing account settings or
  uploading a file, with a card that shows the page.
- **Computer use, rebuilt** - Row-Bot works in an app on your computer with the
  real mouse and keyboard while you watch, looks at the window after every step
  and carries on by itself. A Stop bar on your screen ("Row-Bot is using …")
  ends it at once with Esc; the chat's Stop works from any device. Use the mouse
  yourself and Row-Bot pauses and asks "Carry on?". It asks the first time it
  uses each app in a chat, and never types passwords, codes or card numbers.
- **In the chat** - "Using the browser" or "Using Microsoft Edge" with a live
  picture; tap it to watch. Models that see images look at the page or window
  after each step.

### Pages And Questions

- **Pages** - ask for a plan you can approve step by step, a checklist, a
  dashboard, options to compare, a form or a small calculator, and Row-Bot makes
  an interactive page beside the chat (full screen on a phone). Approve, change
  or skip steps, then send your decisions in one go; nothing is sent until you
  click. Pages remember what you tick on every device, follow light and dark,
  download as HTML and are all in Library › Pages. A page runs apart from
  Row-Bot, with no internet and no access to your chats, files or tools.
- **Questions with options** - Row-Bot can ask you a question in a card: tap an
  option, write your own answer or skip. It works in the app, from helpers and
  workflows, and in Telegram, Discord, Slack and WhatsApp. An answer is never
  taken as an approval.

### Outlook And X

- **Outlook, through your own Microsoft app** - connect an Outlook or Microsoft
  365 mailbox (outlook.com too) with an app you register in Microsoft Entra; no
  client secret. Sign in on this computer, or from a phone with a code. Row-Bot
  can search, read, draft, file and send mail and manage your calendar;
  sending, replying, forwarding, deleting and invitations always ask first.
- **Microsoft 365 setup asks for your tenant** - connecting a Microsoft 365
  (Work IQ) server asks for your Microsoft Entra tenant ID instead of failing,
  and says it needs an admin and Copilot Credits. A setup step that fails says
  what went wrong.
- **Several X accounts** - connect more than one X account in Settings › Apps ›
  X and remove any one on its own. Every post, reply, quote or delete names the
  account it goes out as; its card shows that account, the whole text and each
  picture or video, and only you can approve it, even under Auto. If X doesn't
  confirm a post, Row-Bot checks the account's latest posts instead of sending
  it again.

### Privacy

- **Incognito chats** - start one from New chat ▾ › New incognito chat, or turn
  any chat incognito from its ⋯ menu (in a channel chat, `/incognito on`).
  Row-Bot and its helpers work as usual and can still use what they remember,
  but nothing in an incognito chat is read for memory. Row-Bot saves to memory
  from it only when you tap Save on its card, under every approval level.
  Turning incognito off never reaches back: memory reads the chat only from
  that moment.
- **Install stats** - once a day, Row-Bot sends its maker a random ID, its
  version and your system (Windows, macOS, Linux or Docker), nothing else, so
  its maker can see how many installations are in use. It is on by default and
  goes to Row-Bot's stats service on Cloudflare. Cloudflare sees your IP
  address, as for any connection, and the service counts how many
  installations reported from each country each day; it never stores the
  address, and never keeps the country with your installation's ID. Records
  are deleted after 35 days; only totals without IDs are kept. Turn it off in
  Settings › System › Privacy ("Share install stats") or with
  `ROW_BOT_INSTALL_COUNT=0` on a server or in Docker; the same page can delete
  what was sent and lists everything else Row-Bot contacts.

### Approvals

- **Auto is reviewed** - under Auto, a reviewer (the chat's own model at its
  lowest effort) approves an action that clearly matches what you asked and
  asks you about anything else. If it can't decide, it asks. Its decisions show
  quietly on the step. Chats, profiles and workflows set to Auto use it.
- **Hands-off** - a new level that runs every action without asking, including
  the ones Auto still asks about. You choose it on purpose, after one clear
  warning, and Row-Bot shows it while it's on.
- **Plain words** - approvals and steps name the app and what it will do
  ("Allow Stripe to create a product?"), never a tool's raw name. On a phone the
  card no longer shows a keyboard shortcut.
- **Helpers ask in your chat** - when a helper agent needs an approval, the
  card shows in the conversation that started it.

### Work In The Background

- **Servers and long commands** - Row-Bot can start a dev server or a long
  command and carry on with the conversation. It asks first, as it does for a
  command; follow, read and stop them in the chat and in Monitor. They stop
  when Row-Bot quits.
- **Helpers follow the conversation** - helper agents use the chat's model and
  reasoning. Ask for another ("use a helper on Sonnet at low effort") or use
  `/agent --model … --reasoning …`. A helper keeps the chat's apps; a read-only
  helper only reads them. Its row and header say which model and reasoning it
  runs on.
- **Stop is immediate** - Stop ends a cloud model's request at once. Before, a
  request still waiting on the provider kept the turn at "Stopping…" until the
  provider answered, on Linux and in Docker for every provider.

### Browser, Video And Files

- **Apps on this computer** - Row-Bot's browser opens a local development
  address once you allow it in that chat; servers Row-Bot started itself need
  no asking. It can take page screenshots at phone, tablet or desktop size.
- **Recordings** - after asking, Row-Bot can record its browser, or the screen
  with Computer Use.
- **Video editing** - trim, speed up, crop, zoom, add titles and captions.
  ffmpeg (about 30 MB) is downloaded once, after asking, and never comes with
  the installer. Intel Macs and Windows on Arm use an ffmpeg you install.
- **Many images at once** - Row-Bot looks at up to 8 images together, and makes
  contact sheets that tile many images, or a video's frames, into one.
- **Send a file** - ask Row-Bot to send a file to your phone or computer (a
  download in the chat on every signed-in device for 7 days, with a notice in
  open windows), or to your own chat on Telegram, Discord, Slack or WhatsApp
  (it asks first).

### Code And Workflows

- **Code folders from any device** - attach a code folder from your phone or
  another computer: choose one in Row-Bot's workspace folder, or clone one
  there. Cloning follows your approval level.
- **A sandbox ready for tests** - Prepare sandbox installs a project's test
  tools with the network on only for the install. Row-Bot offers it when tests
  can't run, and offers to download the sandbox image when you choose Docker.
- **Workflows as a flowchart** - Edit workflow › Steps shows a workflow as a
  flowchart, with labelled branches and loops. Click a step to edit it; a
  problem shows on its step. The list is one tap away.
- **Workflow details** - a Monthly schedule preset, each step shows the apps it
  uses, and Delivery lists only the channels you've set up.
- **A workflow's own folder, timezone and missed runs** - a workflow can work in
  its own code folder, keep its schedule in a timezone you choose (daylight
  saving keeps the time), and run once when Row-Bot starts if it was closed at a
  scheduled time.
- **Always ask me** - makes a workflow step or an app wait for your own
  approval, even under Auto or Hands-off, on a card that shows exactly what
  will be sent.
- **Your Git identity** - Row-Bot no longer sets a Git name or email by
  itself; only you choose who your commits are from.

### Models And Apps

- **Claude with your Claude plan** - Row-Bot runs your own Claude Code,
  installed and signed in by you, for each model call. Row-Bot never reads,
  stores or passes on a Claude credential, and every tool call still goes
  through Row-Bot's approvals. For these runs Claude Code's telemetry, error
  reports and auto-updates are turned off. Settings › Providers says what to do
  at each step: install, sign in, update or check.
- **Favourite models** - favourite the models you use and hide the rest, from
  the model picker's ⋯ menu (or Shift+F10) and in Settings › Models. Setup
  lists your favourites first. Hidden models wait under More models and still
  work.
- **Connect an app from your phone** - a sign-in finishes through Row-Bot's
  public address, by pasting back the address your browser ends on, or with a
  code where the service offers one.
- **Google is ready after sign-in** - the first sign-in turns on the Gmail and
  Calendar access you reviewed, so Google no longer reads Off.
- **App access after Save** - an app's page shows the access you just chose.
- **Clearer refusals** - when ChatGPT or Ollama Cloud refuses a request, the
  error says why. A chat or workflow set to a model ChatGPT no longer offers
  says so and asks you to choose another model.

### Home And Conversations

- **A calmer Home** - one column: a greeting that says the one thing that
  matters, the Ask box, Needs you only when something does, your recent work,
  and Today with only what's real. Home and the sidebar count the same things.
- **Maths** - replies show formulas typeset, written with `\( \)`, `\[ \]`,
  `$$ $$`, or `$…$` where it can't be a price. The typesetting comes with
  Row-Bot and loads only for a message with maths.
- **Deleting a chat** - takes effect at once. Undo still works, and closing the
  window during Undo no longer brings the chat back.
- **Documents** - asking about an empty library answers "No results" instead
  of an error about the embedding model.
- **Background work shows at once** - a workflow run started on its schedule, a
  helper, or an approval raised in another chat appears in the sidebar, Home and
  Monitor straight away, without reloading. Monitor and Needs you also update
  at once when a channel, app or plugin starts or stops needing you.
- **No "reconnecting" notice for nothing** - "Desktop features are
  reconnecting…" no longer appears after a reload or on Home; it shows only when
  something you asked for is waiting on it. Reloading a Home tab stays on it.
- **Fixes** - the sidebar stops spinning when a reply has finished; Row-Bot no
  longer says an app isn't connected while your apps are still connecting; a
  conversation is never left blocked when a reply's end couldn't be recorded; a
  reply no longer leaves an empty "Paged content" row; Conversation details
  open with one tap after resizing between desktop and phone; a Settings switch
  made while another tool setting was saving no longer loses your other
  settings, and switching a tool no longer makes a window fail to connect for a
  moment or gets stuck "finishing your last change" on Windows.

### Windows And macOS

- **One firewall question on Windows** - with phone or LAN access on, Windows
  Firewall asks about Row-Bot once, not after every update. The server now runs
  from one place that updates keep.
- **Quit & Reopen on a Mac** - Row-Bot opens again after "Quit & Reopen" (for
  example after allowing Screen Recording), and quitting Row-Bot quits all of
  it.
- **Row-Bot in the Dock** - the Dock, Cmd-Tab and Force Quit show Row-Bot and
  its icon, not "Python 3.12".
- **Libraries with security fixes** - aiohttp, certifi, mcp, Pillow 13, pypdf
  and the WhatsApp bridge's follow-redirects are updated to releases that fix
  published advisories.

### Upgrade Notes

- **From 5.2.1 or the beta, in the background** - Row-Bot downloads 5.3.0 and
  says Restart to update. From 5.1 or 5.0, read the 5.2.0 notes below: the move
  to 5.2 needs the full installer once.
- **Claude, set up again** - the old Claude sign-in is gone. On first start
  its saved tokens are deleted, and a profile that used it says once: "Claude
  now works through Claude Code. Set it up again."
- **Auto may ask a little more** - Auto now asks about anything that doesn't
  clearly match your request, and each review is a small call to the chat's
  model. Choose Hands-off for a chat or workflow that should never ask.
- **Workflow schedules** - existing schedules keep their times: on first start
  they are given the computer's current timezone. Existing workflows keep no
  code folder and keep skipping runs missed while Row-Bot was closed; a
  one-time run missed while closed still runs once on start, as before.
- **Your X account** - your existing X sign-in becomes your first account the
  next time Row-Bot reaches X (at start-up when X is on, when you press Check,
  or on the first X action); until then it shows as "Your X account · Signed in
  before Row-Bot 5.3". Nothing needs re-entering. To add another account,
  switch to it on x.com in your browser, then choose Add another account.
- **Computer use** - it now uses your real mouse and keyboard while you watch,
  with a Stop bar on screen; you can stop it with Esc at any time.
- **Background commands** - a job started with `&` inside a command now stops
  when that command finishes; an app a command opens keeps running as before.
  Ask Row-Bot to start a server instead.
- **Windows Firewall, once more** - after updating to 5.3, Windows may ask
  once about `Row-Bot Server` in Row-Bot's `versions` folder; after that it
  doesn't ask again.
- **macOS** - a Mac that updates in the background shows Row-Bot's icon in the
  Dock straight away. The name "Row-Bot", and the Quit & Reopen fix, arrive
  with the 5.3 DMG.

### Known Issues

- **The first time on a Mac** - when Row-Bot first works in your Documents
  folder, macOS asks for permission, and the command waits until you answer.

---

## v5.3.0-beta.1 - The First 5.3 Beta

The first 5.3 beta, delivered through 5.2's background updates on the Beta
channel. Everything in it is in v5.3.0 above.

---

## v5.2.1 - Fixes For The Mac, Skills And Sign-In

A fix release, mostly for the Mac. On a Mac installed from the DMG, documents,
Row-Bot's browser, Computer Use and Skills now work as they do on Windows and
Linux. Row-Bot 5.2.0 updates to 5.2.1 in the background.

### Mac

- **Documents process on a Mac** - processing never started on macOS (since
  5.0). It does now, from Settings › Documents and from a chat.
- **Browser Automation and design exports** - installing Row-Bot's browser works
  with the current Playwright build, so design exports to PNG, PDF and
  PowerPoint work on a Mac too.
- **Computer Use installs** - Cua Driver installs on macOS, on slower
  connections too, and then asks for the macOS permissions it needs.
- **Skills** - Settings › Skills lists your skills, and adding a featured skill
  opens it, on a Mac installed from the DMG.
- **Background processes** - Developer background processes, such as a dev
  server, need Windows, Linux or a Docker workspace; on a Mac, Row-Bot now says
  so and suggests running the command in the conversation.

### Everywhere

- **A locked keychain** - when the system keychain is locked or unavailable,
  connecting ChatGPT or xAI says so and how to unlock it, instead of reading
  "Connected", and never blocks connecting the other one.
- **Downloads that fail say so** - a browser, Cua Driver, voice or search model
  download that fails says what failed and what to do next, instead of
  "Row-Bot couldn't confirm that".
- **Files on this computer** - the app asks which folder it may use, and starts
  with it.
- **Updates** - after Check now, the page's header shows the new check time.
- **Running times** - a step that ran for 6 minutes 59.6 seconds reads 7m, not
  6m 60s.

### Upgrade Notes

- **From 5.2.0** - Row-Bot downloads 5.2.1 in the background; restart when it
  says Restart to update.
- **From 5.1 or 5.0** - read the 5.2.0 notes below: the move to 5.2 needs the
  full installer once.
- **Files on this computer** - if you added it in 5.2.0, remove it and add it
  again to choose its folder.

### Known Issues

- **Windows Firewall may ask again after an update** - with phone or LAN access
  on, Windows can ask once more after each update. Allow it; a later release
  keeps one fixed path.
- **The first time on a Mac** - when Row-Bot first works in your Documents
  folder, macOS asks for permission, and the command waits until you answer.
- **Maths in replies** - formulas show as plain text, sometimes with LaTeX
  marks such as \\( and \\).

---

## v5.2.0 - Updates In The Background, Lower Costs & Every Device

Row-Bot now keeps itself up to date in the background: it downloads only what
changed, prepares the new version next to the one you are using, and switches
in seconds when it restarts. Windows installs for your account only, without
administrator rights, and every installer is smaller. Conversations cost less
and run longer: Row-Bot caches what it can, trims old tool output, and records
what each model call uses. Every device you sign in from can now do what the
desktop app can, from Google sign-in to backups. Read **Upgrade Notes** below
before upgrading from 5.1 or 5.0.

### Installing And Updating

- **Updates in the background** - about once a day Row-Bot checks for a new
  release, downloads only what changed (typically a few MB rather than the
  whole installer), checks every file, and prepares the new version while you
  keep working. Nothing changes until Row-Bot restarts.
- **Restart to update** - when the update is ready, the sidebar and the tray
  say **Restart to update**, and Row-Bot switches in seconds. If something is
  running, it can wait until Row-Bot is idle or until you quit; if you ignore
  it, the update installs the next time you quit. Goals that were working
  carry on after the restart.
- **Your choice** - background checks and downloads are on by default. Turn
  either off in Settings › Updates; first launch says where.
- **Safe to go back** - if a new version doesn't start, Row-Bot goes back to
  the previous one by itself and doesn't download that version again unless
  you ask. **Repair** in Settings › Updates goes back on request.
- **From any of your devices** - a phone or another computer signed in to your
  Row-Bot can see what is downloading and restart into a ready update.
- **Windows installs per user** - no administrator rights and no wizard pages,
  into `%LocalAppData%\Programs\Row-Bot`, with a few plain steps on screen, and
  Row-Bot opens when the installer finishes. Updates no longer ask for
  administrator approval.
- **Windows Firewall names Row-Bot** - with phone or LAN access on, the program
  that listens is Row-Bot, signed by Row-Bot, not "Python".
- **Smaller downloads** - the Windows installer is about 420 MB (731 MB in
  5.1), the macOS DMG about 930 MB (1.09 GB) and the Linux tarball about
  790 MB (846 MB). Browser Automation uses Chrome or Edge on every system;
  design exports to PDF, PNG and PowerPoint ask once to install Row-Bot's
  browser runtime.
- **Docker** - a container is updated by its host: Settings › Updates says so.
  Pull a newer image as before.
- **What updates contact** - GitHub for the release, and, only when libraries
  changed, the Python Package Index and PyTorch's download server. Every file
  is checked against a published checksum. No telemetry.

### Lower Costs, Longer Conversations

- **See what each call uses** - every model call records its tokens and cost,
  and Row-Bot shows them per conversation.
- **Caching that sticks** - a stable request head, per-conversation cache keys
  and cached conversation tails on Claude routes mean repeat turns are cheaper
  and faster; local models stay warm between turns.
- **Old tool output steps aside** - it is cleared in jumps rather than
  rewritten every call, and long results stay reachable by handle instead of
  filling the context.
- **Compaction at the right moment** - near the limit, after clearing, on a
  calibrated estimate; small-window models get a leaner first turn without
  losing any tool.
- **Cheaper background work** - memory extraction, Dream Cycle, documents and
  goal checks use the same model at the lowest effort, with caps and
  structured answers; helper agents keep the conversation's model.

### Every Signed-In Device

- **One owner** - every device you sign in from can do what the desktop app
  can.
- **Sign in to Google and X from anywhere**, through Row-Bot's public address.
- **Backups from any device** - download a backup, or restore one, from a phone
  or another computer.
- **Times that read right** - remote devices in another timezone show saved
  times correctly.
- **Cloudflare Tunnel** - forwarding metadata is accepted for remote access,
  with docs for setup and forwarding-header errors.

### Conversations, Channels And Models

- **Channel threads are their own conversations**, and `/new` works.
- **A reply never shows twice**, a sent message leaves the composer at once,
  and a reply cut short by the output limit says so on every route.
- **Move a conversation to a local Ollama model** from another provider; local
  models' text tool arguments stay as text.
- **ChatGPT sign-in** - an expired sign-in says "Sign in to ChatGPT again" with
  Reconnect instead of "interrupted"; a sign-in finishes even if you close the
  page; an expired access token renews by itself.

### Apps, Documents And Developer

- **Apps** - "Needs attention" says why (for example, an app's tools changed),
  and Fix completes; an app that needs attention stays listed in chats with
  its reason. Abandoned sign-ins recover, and approval cards are readable.
- **Gmail and Calendar** - parallel reads no longer crash Row-Bot, and their
  tools use far less memory.
- **Documents** - one list and one action, honest counts and pauses, and no
  failure from a deferred index. Memory vectors are stored by meaning with
  small saves.
- **Developer** - helpers finish cleanly, read-only helpers can read the code
  folder, the Git tab shows the agent's pull request, and conversations keep a
  stable tool set.

### Reliability, Security And Privacy

- **Four security gaps closed** - the shell's safe list, `read_url` server-side
  request forgery, keys in child process environments, and channel approval
  buttons.
- **Untrusted tool results are fenced**, and screen and camera captures ask
  first; web pages are read from Row-Bot's own browser.
- **Plugins** - worker plugins get an isolated environment in packaged builds.
- **Recovery restore** brings back the usage ledger.
- **Replies on a Mac** - on a Mac installed from the DMG, settings could not be
  saved, so every reply stopped with "The response was interrupted". Both work
  now.

### Upgrade Notes

- **From 5.1 or 5.0, once with the full installer** - the old version updates
  to 5.2 the way it always has. After that, updates download in the
  background.
- **Row-Bot closes while 5.2 installs** - after the download, 5.0 and 5.1 show
  "Disconnected" and close. That's expected: the installer's window then says
  it is updating Row-Bot, and Row-Bot opens again by itself when it finishes.
- **Choosing Beta in 5.1** - if 5.1 says the settings changed somewhere else
  when you pick the Beta channel, reload and pick Beta again.
- **Windows** - 5.2 moves Row-Bot from Program Files to your account and asks
  once for administrator approval to remove the old copy. If you decline,
  Row-Bot 5.2 installs and opens anyway, and Settings › Updates offers **Remove
  the old Row-Bot** later, in the desktop app on that computer.
- **macOS** - Row-Bot now needs macOS 14 (Sonoma) or newer on Apple silicon.
  When the old version opens the new DMG, drag Row-Bot to Applications one last
  time.
- **Linux** - nothing to do; 5.1 installs 5.2 by itself. To run Row-Bot under
  systemd, use `Restart=always` (or `RestartForceExitStatus=75`), so it comes
  back after restarting to update.
- **Your data stays** - conversations, memory, settings and sign-ins carry
  over. Repair can go back to an earlier 5.2 version, not to 5.1.

### Known Issues

- **Windows Firewall may ask again after an update** - with phone or LAN access
  on, Windows can ask once more after each update, because each version runs
  from its own folder. Allow it; a later 5.2 release keeps one fixed path.

---

## v5.1.0 - Apps & Skills, Fewer Approvals & Fixes From Real Use

This release brings every way Row-Bot reaches another service into one place.
Settings › Apps and Settings › Skills replace Integrations, MCP, Plugins,
Accounts and Channels: a catalog worth browsing, one card per app with its ways
to connect, one consent, and a clear choice of what each app may do. Apps then
work where you do: switch them per conversation, mention them, connect one from
a card when the work needs it, see each app's name and logo on its steps and
approvals, and use apps in workflows. The Developer panel asks for fewer
approvals without asking for less, shell commands can no longer touch Row-Bot's
own data, and browser voice uses the speech models you chose. A long round of
fixes from recording demos and from using the desktop app as a person would
comes with it: retry in place, delete with Undo, plainer words, and many broken
or confusing moments made right. Your apps, skills, packages, sign-ins and
channels carry over from 5.0. Read **Upgrade Notes** below before upgrading.

### Apps And Skills In One Place

- **One catalog** - Settings › Apps opens on your apps, then featured apps from
  their vendors (about 100, such as GitHub, Notion, Linear, Atlassian, Stripe,
  Sentry, Supabase and Figma), then the whole official MCP Registry (about
  40,000 records), mirrored on this computer so search is instant and works
  offline. Catalogs update only when you ask, in the background, and a failed
  update keeps the last good copy.
- **Find by the job** - search for an app or for what you want done ("send
  email"), or browse by category. Vendors come before the community, and one
  card stands for each app with all its ways to connect.
- **Ways to connect** - sign in, paste a key, run a program on this computer,
  or use a way built into Row-Bot. Sign-in follows what the service supports:
  Row-Bot's published client document, registration, or your own OAuth app. A
  link or a downloaded bundle can be added from "Add from link or file".
- **One consent** - one sheet says what will happen, where requests go and
  what is saved. An app you sign in to then asks what it can do: Look things
  up (where the service offers it, Row-Bot asks for read access only) or Look
  things up and make changes; other apps choose Read only, Ask before changes
  or Full access. Changes always ask first unless you choose Full access, and
  each tool can be set on its own. A read stays a read: a tool whose name says
  it reads is never treated as a change because of its description.
- **Your apps** - Settings › Apps shows what is connected and what needs you
  (sign in again, add a key, finish setup, turn on), and Home's Needs you lists
  apps waiting on a sign-in, a key or a fix. Turn off stops an app's
  connection at once, Remove can also delete its saved keys and data, a change
  left unfinished can be found and settled, and one Use apps switch stops every
  app everywhere.
- **Skills** - Settings › Skills lists your skills and featured skills from
  official and maintainer repositories, added from their source after a look at
  what they contain (scripts never run when a skill is added). A skill made for
  an app says "Works with GitHub" and whether that app is connected, and an
  app's page lists its skills. Skills go by their own names.
- **Accounts, channels and key tools are apps** - Google (with a step-by-step
  guide that links to each page it needs), X, Telegram, WhatsApp, Discord,
  Slack and SMS, web search and Wolfram Alpha are built-in ways to connect,
  edited in their own pages. Setup Center offers Apps and Skills.
- **Packages** - Hermes recipes and Row-Bot marketplace packages are reviewed
  before they connect, show what they run and may do before they are added,
  and can't grant themselves access.

### Apps In Conversations

- **Choose per conversation** - + › Apps switches an app on or off for one
  conversation; @app keeps a turn to the apps you name; /skill loads a skill
  for the turn. All stay within the conversation's agent profile.
- **Suggested in place** - when the work needs an app you haven't connected,
  the conversation shows a Connect card from Row-Bot's own catalog, never a
  download suggested by a web page. An app you added but turned off offers Turn
  on; one that only looks things up offers Allow changes when the work is a
  change; an app switched off in the conversation is named as off instead of
  worked around.
- **Named on every step** - tool steps and approvals show the app's name and
  logo, and approvals read their arguments in words.
- **Interactive app views** - apps that offer MCP Apps views can show them in
  the conversation, in a sandboxed frame, behind the same approvals, following
  the page's theme.
- **Workflows with apps** - workflow steps name the apps they use and discover
  app tools as conversations do; an app's locked tools always ask; templates
  such as a GitHub pull-request digest and a daily brief from the web start
  from Workflows.
- **Windows connectors** - on Windows builds with the On-device Agent Registry,
  its connectors appear as a catalog.
- **Composio (optional)** - a separate hosted service that connects many apps
  through one Composio account. It is off until you read its disclosure and
  turn it on in Apps › Advanced.

### Developer, Shell And Approvals

- **Fewer approvals** - one "Apply the sandbox changes?" card applies every
  pending sandbox change, oldest first, and "Approve the rest" covers later
  actions of the same kind until the reply ends, for local code-folder work
  only (edits, branches, commits, detected checks and plain commands). It
  never covers pushes, pull requests, merges, reverts, deletes, installs,
  network actions or the Shell tool.
- **Pull requests from the conversation** - Row-Bot can open a pull request
  for a code folder's branch with the GitHub CLI on this computer, as a draft
  by default and by the conversation's approval mode, with suggested text that
  describes the branch.
- **Commands are what they do** - a Developer command that isn't on a
  read-only list counts as running a command (Ask asks, Auto runs, Block
  refuses), and quoted code no longer hides what a command does. The Custom
  Tool Builder asks before it tests, sets up, creates, enables or promotes a
  tool.
- **Row-Bot's own data stays out of reach** - shell commands that name
  Row-Bot's data folder are refused, and file tools refuse paths inside it.
  "Let the agent read Row-Bot's data folder" in Settings › System makes such
  commands ask every time instead.
- **Developer panel** - confirmations appear beside the button that asked,
  earlier changes open their diff, sandbox changes import oldest first, change
  times read in words, counts agree, the panel refreshes after an agent run,
  new files read as added in Changes, and the Run tab says where commands
  Row-Bot runs for you appear.
- **Undo never deletes work** - Undo on a "Created code folder" card removes
  the folder only while it is still empty; once files are added it keeps them
  and says so. Undo on a "Created design" card asks first.

### Conversations, Goals And Agents

- **Retry in place** - Retry and Send again run the last message again in place
  of its answer instead of adding a second copy, when that turn used no tools
  and nothing is waiting for an approval; a turn that used tools stays on
  record and its retry is sent as a new message.
- **Delete with Undo** - deleting one conversation asks, then offers Undo for a
  few seconds (deleting a selection in the Library still asks once, with no
  Undo); New chat reuses the empty conversation it just made instead of making
  another, and never-used conversations stay out of the sidebar, Home and
  Recent.
- **Follow-ups** - a message typed while the previous one is being confirmed
  stays in the composer on its own instead of joining the sent text.
- **Goals** - answering a goal's question resumes the goal, Needs you lists
  goals waiting on you, goals name their conversation, and a goal shows as a
  small Set a goal until there is one.
- **Agents** - each agent describes itself in the + menu and the New chat menu;
  agent profile details read in words, with Show instructions (an owner-only
  read), editing a copy, and starter templates.
- **Long work** - with a ChatGPT subscription, a long tool call shows its
  progress ("Writing 🎨 Designer · 12 KB…") instead of "Thinking…"; a goal
  whose provider cuts a reply off tries the step once more, then waits for
  you; and provider streams check their time limit once a second instead of
  on every token, so long local replies no longer overrun it.

### Designs

- **Delete a design** - More design actions › Delete design… asks first and
  never deletes a conversation; conversations that used it keep their
  messages.
- **Templates that pass their own Review** - every template passes Review on
  its canvas and opens on the canvas it was made for; storyboard shots and
  phone screens fill their canvas; design chats suggest design work.
- **Fonts** - designs use the 25 font families bundled with Row-Bot (a brand
  taken from a website maps to the nearest one), a preview names any font it
  had to substitute, and offline exports embed the design's bundled fonts
  instead of falling back to system fonts, without the false "pictures from
  the web" warning.
- **Export** - a landing page's PNG is the whole page; exported file names keep
  the design's punctuation; the Export panel collapses after saving; exporting
  without Browser Automation says so and links to Settings › System.
- **Writing designs** - `designer_set_brand` checks every value before saving,
  long pages can be written in parts, and approvals for design and workflow
  actions read in words.

### Knowledge, Memory, Documents And Tracker

- **Memory without the search model** - saving a memory works on a computer
  without the local search model; recall matches words until the model is
  downloaded and the index is built then. A second save of the same memory no
  longer fails, and adding a memory closes once saved.
- **Documents** - processing works on a fresh profile and from Settings without
  a conversation; a document that can't be processed says why and what to do;
  batches show their size and finish with errors you can clear.
- **Knowledge graph** - small graphs label every memory, graph labels stay
  clear of the toolbar, and expanded charts show the whole figure with
  readable tooltips.
- **Tracker** - Settings › Tracker opens a tracker's latest entries, deletes one
  tracker on its own, starts a tracker in a conversation, and logs several
  entries at once; an entry dated by its day reads as that day.
- **Search** - Library search follows your typing, matches every title at
  once in the Library's order (pinned, then newest), reads messages newest
  first with plain-text excerpts, and offers Continue search for older
  history; Ctrl/Cmd+F finds within a conversation.

### Tools, Models And Voice

- **Tools** - `calculate` answers dates, weekdays, durations and text length;
  `read_url` reads PDFs; reminders can be set for an exact time.
- **Ollama** - Ollama's own capability report decides whether a model gets
  tools, vision and thinking.
- **Browser voice uses your models** - Talk and Dictation in the browser use
  the speech engine chosen for each (Whisper or SenseVoice, under Voice ›
  Advanced › Speech engine once SenseVoice is installed); a saved Whisper size,
  a SenseVoice install, or a Kokoro voice and speed applies without a restart;
  a SenseVoice or Whisper model that isn't ready says so and links to Voice
  settings; and Test voice plays in the browser instead of on the host's
  speaker.

### Settings, Home And Monitor

- **Plainer words** - settings, setup, search, approvals and errors use plain
  words; each approval mode says what it does; Home reads memory saves as
  updates.
- **Settings search** - lands on the setting, works from the keyboard, and
  finds settings by more names (for example API keys).
- **Home** - the health tile follows your actual setup (channels you didn't
  start, the first-run model), and the agents card opens the library when there
  is no agent to show.
- **Monitor** - warns when a development checkout serves a client older than
  its source.
- **Notices** - floating notices sit at the bottom centre, above the composer,
  the on-screen keyboard and the install or update notice, never over a page
  header.

### Devices, Browsers And Connections

- **Plain-HTTP network access works again** - a computer that opens Row-Bot at
  a plain `http://` network address can send messages and make changes again,
  not only read.
- **"Disconnected" means disconnected** - only a lost connection reads
  "Disconnected"; a fault in the app reads "Something went wrong", with
  details.
- **Install, update and offline notices** - no longer cover the composer, and
  Firefox and Safari no longer offer a false "Update and reload" on a first
  visit.
- **New windows aren't locked out** - after many sign-ins, the least recently
  used session gives way instead of refusing new windows.
- **Conversations deleted elsewhere** - a conversation deleted in another
  window goes Home with one notice; pinning is one tap; Close in Settings goes
  back to where you were.

### Reliability, Security And Privacy

- **Keys only in the keychain** - app keys and tokens, and Google and X
  sign-ins, are kept in the system keychain, never on command lines, in
  responses or in pasted settings; keys typed into a 5.0 server's headers or
  environment move into the keychain on upgrade, with no plaintext copy left.
- **Reviewed local installs** - local apps run from reviewed locks (npm without
  scripts, Python with hashed wheels, containers by digest, MCP bundles);
  desktop apps are checked first; bundles download only after consent and a
  matching SHA-256, and unpack privately; a restart stops orphaned app
  programs.
- **One safe fetch path** - catalog traffic, logos, previews and downloads
  reach only checked public addresses, honour the system proxy for reviewed
  hosts, never carry credentials to another host, and fall back to a host's
  next checked address when one doesn't answer.
- **Access that holds** - pasted configuration can't pre-approve tools, Auto
  never overrides an app's access, delegated agents keep the conversation's
  apps, and separate Google sign-ins are never merged. Row-Bot adds no
  telemetry.
- **Backups** - leave out upload staging files and name any file they couldn't
  read instead of failing.
- **Windows** - two uploads at once no longer deadlock, and skills, runtimes and
  settings retry while Windows briefly holds a file.
- **Dependency security updates** - pypdf 6.19.0 (eight advisories),
  hydra-core 1.3.7 (GHSA-mwj6-rfh8-7qf4, GHSA-rqx7-p7vv-w7hr,
  GHSA-c3wx-c55w-pxjq; thanks to @katsugtgz), langgraph-sdk 0.4.6
  (GHSA-fvww-7h3r-vfhp) and multidict 6.9.1 (GHSA-54p9-h82j-f925); in the
  WhatsApp bridge, music-metadata 11.16.1 and sharp 0.35.5.

### Testing, CI And Release Pipeline

- **No more stalls** - the test suite no longer stalls; flaky tests were fixed
  at their cause, and the few that couldn't be were removed with their
  coverage kept elsewhere.
- **All three browser engines** - the weekly Firefox and WebKit runs pass, and
  the apps and app-view journeys run nightly on their own server.
- **Live checks** - Notion, Linear, Atlassian, Sentry, Stripe (sandbox),
  Supabase, Context7, Playwright, GitHub and Composio were connected with real
  accounts and checked to read, refresh, turn off, disconnect and remove
  cleanly.
- **Clean security scan** - the OSV scan of every lock file passes, with narrow,
  dated exceptions only for docs-site build tools that have no compatible fix.

### Documentation And Website

- **User guide** - the Apps and Skills guides, apps in conversations, built-in
  ways to connect, Google setup, Windows connectors, Composio and workflows with
  apps.
- **Sign-in document** - Row-Bot's sign-in client document is published at
  `row-bot.ai/oauth/client-metadata.json`.
- **row-bot.ai** - the landing page's story shows the Row-Bot 5 React app, and
  Buddy is transparent on Safari, iPhone and iPad.
- **The assistant knows where things are** - Row-Bot's own feature guide points
  to 5.0's places (the Design panel, Home's tabs, the Settings pages) instead of
  the retired Studios and tabs.

### Upgrade Notes

- **Places that moved** - Settings › Integrations, MCP, Plugins, Accounts and
  Channels are now Settings › Apps and Settings › Skills. Old links, including
  5.0.0's, open the matching page.
- **Everything carries over** - MCP servers, plugins and packages, skills,
  sign-ins and channels from 5.0 appear in Apps and Skills with their settings
  and access.
- **Access you set stays** - a connection saved before this release keeps any
  tool it recorded as asking first. To use 5.1's finer read classification for
  an app, remove it and connect it again.
- **Shell commands and the data folder** - commands that name Row-Bot's data
  folder are now refused; turn on "Let the agent read Row-Bot's data folder" in
  Settings › System if a workflow relied on it (they then ask every time).
- **Developer commands ask more honestly** - commands that aren't on the
  read-only list now ask in Ask mode and are refused in Block mode.
- **Composio is off** until you turn it on.

### Known Issues And Deferred Work

- The Slack app (search and read Slack from a conversation) connects only
  through your own Slack app; the Slack channel for talking to Row-Bot is
  unchanged.
- Composio keeps its grant after you remove it in Row-Bot; revoke it in your
  Composio account.
- Windows connectors need a Windows build that includes the On-device Agent
  Registry.
- Deleting a conversation is sent when its Undo notice ends; closing the window
  first keeps the conversation.
- A conversation counts as never used by its title, so one whose first message
  is exactly "New conversation" is left out of the sidebar and Home (it stays in
  the Library).
- A design with a brand on a system font (such as Georgia) still warns about
  web assets when exported offline.
- Row-Bot's own feature guide, which it reads to answer "where is…" questions,
  still names the 5.0 Settings › Accounts, Channels, Plugins and MCP pages;
  they are in Settings › Apps now (old links open the right page).
- Browser voice: a missing Kokoro voice model reads "Part of Row-Bot isn't
  responding." instead of naming it, and Talk without a Whisper model is told
  to set one up "before using Dictate". Install them from Settings › Voice.

---

## v5.0.0 - New React App, Conversation-First Workspace & One-Click Fixes

This major release replaces Row-Bot's NiceGUI interface with one React app
and rebuilds the workspace around the conversation. Designs, code folders,
goals, delegated agents, approvals and the terminal now live with the
conversation that uses them; Home opens on an Overview of what needs you; a
fresh profile asks one question, "How should Row-Bot think?", and never runs
on a model you didn't choose. Approvals can be answered wherever you are,
Monitor keeps its checks and offers one fix per problem, phones and other
computers connect with a self-renewing QR code, and your profile can be backed
up and restored. Underneath, the server is plain FastAPI run by uvicorn, about
65,000 lines of NiceGUI-era code are gone, and the test and release pipeline
runs each genuine test once. Local-first defaults, approval gates and the
single-owner access model are unchanged. Read **Upgrade Notes And Breaking
Changes** below before upgrading.

### One App, Rebuilt In React

- **React is the only interface** - the desktop window, browsers, phones,
  tablets and server mode all open the same React app at `/app-v2/`. `/`
  redirects there and keeps its query string; a remote browser without a
  session goes to `/connect` first.
- **Plain FastAPI server** - the app server is a FastAPI app run by uvicorn,
  using HTTP and server-sent events only (no WebSockets). Start-up, shutdown
  and cleanup keep their order, responses are compressed and the event stream
  is never compressed or buffered. NiceGUI and 16 locked packages left the
  dependency set.
- **Background work sees what you are doing** - Dream Cycle, memory
  extraction, checkpoint and thread cleanup, browser tab eviction and the
  status tool now see turns running in the app, and sending a message or
  opening a conversation marks you active, so background jobs wait while you
  work and never extract from the conversation you have open.
- **One launcher per data folder** - starting Row-Bot again from a shortcut
  while it runs brings the running app forward instead of starting a second
  instance against the same profile.
- **Reconnects by itself** - after a server restart or a lost connection, open
  windows reconnect, reopen the conversation and keep unsent drafts, with
  Reconnect offered instead of a dead end.
- **Errors that say what to do** - every server error reads as one sentence
  with at most one fix (Retry, Reconnect, Choose a model, open the exact
  setting, or Send now); an unexpected one shows its code under Details.
- **Quiet background notices** - plugin load failures, tunnel start-up
  failures and token warnings arrive as short floating notices, once per
  device per start, and start-up warnings are listed in Monitor.
- **A desktop window that behaves like an app** - native windows get a
  right-click menu (Cut, Copy, Paste, Select All, never on password fields),
  message text can be selected and copied, the Windows clipboard keeps accents
  intact, and exports and downloads use the native Save dialog and land where
  you chose.
- **Buddy desktop overlay in React** - the torn-off Buddy is now part of the
  React app: it follows the selected conversation's turns, drafts and
  approvals, docks back reliably, keeps its desktop features through long
  sessions, and places itself correctly on high-DPI and multi-monitor setups.
  The sidebar Buddy is larger and wears an activity ring.

### A Redesigned Workspace

- **Sidebar** - New chat (Mod+Shift+O) or a new chat with an agent, Home,
  Agents (favourite profiles start a chat in one click; All agents opens the
  profile library), and conversations by date with pinning and a type filter
  (All, Chats, Designs, Code, Workflows) that covers every conversation, not
  only the most recent pages. Settings and the attention indicator sit in the
  footer; the collapsed rail keeps every destination as a labelled icon.
- **Home** - five tabs: Overview, Workflows, Knowledge, Monitor and Insights.
  Overview greets you with Buddy and an Ask box, then Needs you (approvals,
  problems and setup, with their fixes in place), Continue where you left off,
  today's agents and workflow runs, Since yesterday evening, and Learned this
  week.
- **Conversation details card** - a floating card beside the chat shows what
  the conversation is Working on (designs, code folders, the browser), its
  goal, its outputs and its agents. Below desktop width it opens as a sheet.
- **A calmer transcript** - a centred reading column with speaker markers
  (your Buddy's image for Row-Bot, a person icon for you), one activity row
  per turn ("Used 3 tools · 1 failed") that expands into its steps,
  highlighted code with Copy and Download, tables that copy as CSV, citations
  as source chips, link chips, inline PDFs, generated media shown once, and
  agent runs marked where they start, finish or fail.
- **One composer field** - paste screenshots, drop files or pick several at
  once, with limits stated up front (25 MB a file, 32 files, 100 MB a
  message); attachments show as thumbnails with progress and Retry, and Send
  waits for uploads still running. `/goal`, `/reasoning`, `/profile` and
  `/agent` run with their argument, `@` mentions agent profiles, write targets
  and files, active skills show as chips, and Send turns into Stop.
- **Messages that wait their turn** - a message sent while Row-Bot works waits
  in one list above the composer with Send now, Edit and Discard; Stop pauses
  waiting messages, and nothing is ever sent twice.
- **Stop keeps what was written** - a stopped reply stays in the conversation
  with a Stopped marker, also after a reload.
- **Conversations name themselves** - a new conversation takes its first words
  at once and a short descriptive name after the first reply.
- **Command palette (Ctrl+K / ⌘K)** - one search across conversations
  (including message text), commands, settings and saved workflows. It
  understands plain intents in any word order ("connect a model", "turn on
  developer tools", "phone", "connect telegram", "dark mode"), lists settings
  switches as actions showing their current state with Undo, ranks message
  matches above scattered letter matches, lists the open design's commands,
  and Enter runs only a result that matches what you typed.
- **Library and conversation menus** - each conversation's menu pins,
  renames, exports as Markdown or PDF in one step, and deletes. The Library
  lists every conversation with type filters, search and multi-select (Select
  all, Clear all) to pin, export or delete many at once, with deletion
  progress shown. Deleting the open conversation keeps the app connected.
- **Appearance** - bundled Geist type, light and dark themes that follow the
  operating system until you choose, plus accent colour, density and reduce
  transparency in Settings › Appearance.
- **Phones and tablets** - phones get one header per page, a one-line
  composer, panels as full-screen sheets and 44 px touch targets throughout;
  tablets keep centred dialogs; Settings keeps its search at every width.

### First Run And Models

- **No preset models** - a fresh profile has no chat, vision, image or video
  model until you choose one; the built-in `qwen3:14b`, `gemma3:4b`,
  `gpt-image-1.5` and `veo-3.1` presets are gone. Channels, workflows, Dream
  Cycle, memory extraction, delegated agents and Buddy's Hatch wait or reply
  politely until a model is chosen, and removing a provider keeps your saved
  default (shown as unavailable) instead of falling back to another model.
- **"How should Row-Bot think?"** - the first run asks one question: On this
  computer (Ollama detected and re-checked automatically, with install steps
  for your operating system and your installed models listed), With my
  subscription (ChatGPT, Claude or Grok with a device code that is checked
  automatically), With an API key (OpenAI, Anthropic, Google Gemini and
  OpenRouter first, the rest under More providers; each key is checked before
  it is saved), or a custom endpoint. The pick becomes your default, a
  one-message test runs and Home opens; if another assistant's data is found,
  an import is offered. It replaces the setup wizard.
- **Setup Center** - the remaining areas live in Setup Center, which counts
  done and skipped areas separately and reads their real state.
- **An honest model pill** - the composer's model pill shows a local or cloud
  glyph, "Chat only", "Choose a model", or "Unavailable" with the reason and
  Reconnect or Choose another model. It never reads "Ready" for a model that
  cannot run.
- **One model list everywhere** - the composer and the Brain, Vision, Image
  and Video pickers share one grouped, searchable list with billing tags
  (Subscription, Pay per use, Credits, Local · free), so subscription models
  such as ChatGPT and Claude subscription models can be chosen as Brain and
  Vision. Vision defaults to "Same as chat model", and attaching an image to a
  model that can't see images says so and offers Choose a vision model.
- **Settings › Models** - rebuilt as plain rows with readable model names,
  labelled icon buttons and the default model renamed "Brain model".
- **Voice** - Settings › Voice installs Whisper at the chosen size, showing
  its download size and source first; Realtime Talk says it is paid per minute
  through OpenAI.
- **Custom endpoints** - refusals show inside the dialog, the list stays put
  while it refreshes, and an endpoint that doesn't answer reads Unavailable
  instead of waiting forever.

### Doing Things By Conversation

- **Designs and code folders on request** - ask for a deck or an app and the
  assistant creates the design or a code folder named after the request, then
  keeps working in it. A card in the transcript offers Open, Rename and Undo.
  Wording alone never creates or binds anything, and the old keyword-based
  setup before a turn is gone.
- **Existing folders and clones** - "use my <name> folder" binds a registered
  code folder by name, or offers Choose folder when none matches; "clone
  <address>" shows a clone card, you choose where it goes, and the
  conversation continues in the new folder. A "Using code folder" card offers
  Open and Undo, which unbinds the folder and keeps its files. The model never
  picks a path.
- **Setup cards** - when work needs a tool that is off, such as web search or
  Developer tools, the transcript asks "Turn on <tool>?" with Turn on and Not
  now through the approval-gated settings change; a missing account or channel
  shows a Connect card that opens its setup. Not now is final for that
  request.
- **Goals without a turn limit** - set a goal from the conversation details
  card or with `/goal`. It starts at once and continues after each turn until
  it is done, with no turn limit by default and optional turn and time limits.
  The goal card shows the turn, time running, tokens, the latest progress
  reason, Pause or Resume, and Stop.
- **Goals that know when to stop** - a goal pauses with its reason after two
  turns without progress or when the same step fails three times; it waits
  out a provider's rate or usage limit and continues when the limit resets
  (or pauses and says so when the provider gives no time); approvals pause it;
  a conversation's goal continues after Row-Bot restarts, while a channel goal
  pauses.
- **Delegated agents in reach** - every agent appears in the transcript as it
  starts, finishes or fails, and in the details card's Agents with Stop and
  Message. An agent's own conversation opens with "Task from the parent
  conversation" instead of its internal handoff prompt and offers a compact way
  back to the parent. Agent work interrupted by a restart can be resumed or
  dismissed.

### Approvals Answered Where You Are

- **One place for every approval** - approvals from workflows, other
  conversations and delegated agents appear in the attention indicator's list,
  in Overview's Needs you, as a floating notice and in Buddy, each with
  Approve and Deny in place. A delegated agent's approval can be answered in
  its own conversation or in the parent's.
- **Approvals wait until answered** - approvals no longer expire after 30
  minutes by default, and each shows how long it has waited. A timeout set
  explicitly on a workflow step still applies, and while a run waits, the same
  workflow's next scheduled run is skipped and says so.
- **Truthful outcomes** - a denied action ends the turn with your answer
  instead of letting the model try another way, its step reads as skipped
  rather than spinning, and tool results tell the model whether approval was
  needed, given or denied. Stop withdraws every approval the turn was waiting
  on.
- **Survives restarts** - a pending approval comes back with its card after a
  restart, and conversations waiting for one are marked in the sidebar.
  Ctrl+Enter approves only outside text fields.

### Design, Code, Terminal And Computer Use Panels

- **Design panel** - a design opens in its conversation's Design panel: a
  canvas with a page strip, Edit with an inspector that uses font and logo
  pickers instead of raw fields, drafting from a brief in one step with
  "Drafting · …" progress, add and delete pages with Undo, a Size menu (16:9,
  4:3, 1:1, A4, 9:16 phone) that re-fits every page, full-screen Present,
  Review with per-issue Fix and "Fix all safe issues", brand colours and fonts
  "From a website", and Duplicate.
- **Export and publish** - Export is four format buttons; on this computer one
  click saves into the workspace's Exports folder with Open and Show in
  folder. Publish asks once, then Share shows the link with Copy, Open, a QR
  code drawn locally, and Unpublish.
- **Developer panel** - a code folder opens in its conversation's Developer
  panel with a status strip (folder and branch) and Changes, Files, Run and
  Git tabs; it opens on Changes when there are some and reads the folder
  afresh each time. Shell operators such as `&&` and `|` are explained before
  a command is sent, Stop all processes ends everything the folder started,
  and a missing or signed-out GitHub CLI shows the Connect GitHub card.
- **Custom tools** - Settings › Tools lists custom tools with add from a
  folder, Test, on and off, and remove; test commands that need approval use
  the standard approval card.
- **Interactive terminal** - in the desktop app, a real terminal docks under
  the conversation: keystrokes, colours, history, tab completion, Ctrl+C and
  Stop, a resizable height remembered per device, Ctrl+` to show or hide it,
  and a full-screen sheet on phones. "Open in your terminal" opens your own
  terminal app at the code folder without Row-Bot's keys in its environment.
- **Computer use card** - a Computer Use turn shows "Using your computer" with
  the app, the latest picture (kept in memory only), Pause to take over,
  Resume and Stop.

### Workflows

- **Run in one click** - Run starts a workflow at once and the run drawer
  follows it live until "Run finished"; New workflow opens on the page, like
  Edit; Overview offers "Run <name> again" for a failed run.
- **Clearer editor** - "Send results to" is In this app plus a checklist of
  your configured channels, prefilled from your defaults; agent profile and
  model pickers; Duplicate (the copy starts switched off, without a
  schedule); typing `{{` suggests date variables and earlier steps' results;
  leaving with unsaved changes asks first; a one-off time that has already
  passed is refused.
- **Webhook triggers** - the trigger shows its address with Copy and the
  secret sent as the `X-Row-Bot-Webhook-Secret` header, plus an explicit
  "Make reachable from the internet" that asks first.
- **Honest run history** - runs that a previous process left unfinished are
  settled as stopped at start-up instead of reading "running" for months.

### Knowledge And Memory

- **Knowledge graph** - Home › Knowledge draws the graph with WebGL and lets
  it settle visibly, shows up to 2,000 memories by default and up to 5,000
  with Show all, and searches the whole library.
- **Everything about memories in one place** - status and type filters, the
  Review queue, bulk select and delete, full details, Add memory and the
  activity logs moved into Knowledge; Settings › Memory keeps the settings.
- **Reliable recall with parallel agents** - recalling a memory no longer
  counts as a change to it, so agents recalling at the same time keep using
  semantic recall instead of falling back to word search, and recalls no
  longer rewrite wiki vault files.
- **Readable wiki vault names** - articles keep readable `<Subject>.md` names
  under an ownership manifest, so the app only writes or removes articles it
  created. A renamed memory's article is renamed with it, a clash gets a short
  suffix instead of overwriting anything, and the vault status reads quickly
  on large vaults.
- **Document processing model** - documents are processed with the "Model for
  documents" chosen beside the queue rather than the last conversation's
  model.
- **Clearer relation editing** - vague relation types are refused with an
  explanation before anything is saved.

### Monitor, Insights And One-Click Fixes

- **Checks that run and are kept** - Monitor's local checks run shortly after
  start and every 15 minutes; connection checks (Ollama, the Google, X and
  GitHub sign-ins, and internet reachability) run hourly while "Check
  connections every hour" is on, and whenever you ask. Results are kept with
  their time, so tiles no longer fall back to "Not checked".
- **A fix for every problem** - each warning or failure comes with one fix on
  Monitor's tiles, its detail drawer, Needs attention and Overview: restart a
  stopped channel, renew a Google or X sign-in, choose the default model, open
  the exact Settings row, or check again.
- **Attention indicator** - a sidebar indicator appears only when something
  needs you (a problem, an approval or an update) and stays quiet otherwise;
  an update offer can be put off with Remind me later.
- **Honest Insights** - review-only proposals offer no Apply, an applied
  proposal says what it did, and each insight records the model that found it
  and says when it may be out of date.

### Devices And Remote Access

- **Devices & remote access** - the Settings page that replaces Remote Access.
  Connect a phone or computer detects the ways in (Tailscale, Same Wi-Fi, or
  the internet through your public link), shows one QR code backed by a
  one-time, 10-minute invitation that renews itself, waits for the device and
  then shows Connected with Rename and how to install Row-Bot on that phone.
- **Your devices** - each device with "This device", when and where it was
  last seen in words, Rename, and Sign out, which ends every session of that
  device.
- **Advanced** - where Row-Bot listens, one list of allowed addresses applied
  live, the Tailscale share with Stop sharing, the tunnel provider and token,
  and one Public line with the address, Copy and Stop.
- **Sessions renew themselves** - invited devices renew their session in the
  app and never revive a revoked one. Tailscale's own consent page is linked
  when it asks, a Serve conflict comes with next steps, and Same Wi-Fi is
  offered only while Row-Bot listens on the network.
- **Tunnels never outlive Row-Bot** - tunnels close on every exit, agents a
  crash left behind are stopped at the next start, agents Row-Bot didn't start
  are never touched, and Devices & remote access and Monitor report the real
  tunnel state.
- **SMS and plugin webhooks through the tunnel** - Twilio messages and plugin
  webhooks reach Row-Bot through the public link and are checked by their own
  Twilio signature or webhook secret; every other route still needs a
  session.

### Connections, Plugins, MCP And Skills

- **One connect sheet** - Telegram, Slack, Discord, SMS, WhatsApp, Google, X,
  GitHub and plugin setup each use numbered steps with links. Channels add
  "Send a test message to me" (confirmed, one message to your own account),
  WhatsApp shows its live QR code and Reset session, a channel that needs a
  public address opens the tunnel and shows "Reachable at <address>", and X
  shows its callback address with Copy.
- **Accounts that agree with Monitor** - one GitHub status shared with
  Monitor, stored Check results, and Google's short-lived access tokens and
  X's expiry read correctly.
- **Reviewed plugin changes** - install, update, prepare and uninstall show a
  review (version, source, checksum, permissions and disclosures) and run only
  after you confirm. Marketplace downloads require the index's checksum and
  verify it, remote index entries download their source archive, plugins that
  run in their own worker get a reviewed Prepare step, and a plugin that fails
  to load says so.
- **MCP servers** - Add a server takes arguments one per line and environment
  values and headers as masked name and value rows; "Add and connect" saves,
  tests, accepts tools, turns the server on and connects, stopping at the
  first step that needs you. Enable in chat is on the MCP page, the Node.js
  runtime install recovers from an interrupted install, and saved servers
  connect reliably.
- **Skills** - public skill search answers quickly (GitHub keyword search uses
  the browse index, sources are read in parallel and partial results show as
  they arrive); a skill opens in its own dialog with Install, and new skills
  are available in chats by default. Skills created or edited in Settings
  reach the agent without a restart.

### Settings And Your Data

- **Settings regrouped** - six groups (General, Models, Knowledge,
  Capabilities, Connections, System) with 19 pages and a search over pages
  and individual rows.
- **Saved as you go, with Undo** - every field saves at once and shows "Saved
  · Undo"; the Save and Revert buttons are gone except for typed credentials
  and editors such as a custom endpoint or MCP server. Unbinding a resource and
  dismissing an insight can be undone too, and Settings shows times, states
  and names in words rather than raw dates and ids.
- **Back up and restore** - Settings › Data › Back up now writes one zip to
  the workspace's Backups folder, without keys, sign-ins, sessions, caches,
  logs or runtimes, with webhook secrets and MCP headers and environment
  values blanked, and lists what to set up again. Restore from backup, in the
  desktop app, checks the archive (a foreign, newer or unsafe one is refused),
  applies it at the next start, keeps the current profile aside in
  `before-restore-<time>` and rolls back if anything fails.
- **Export conversations** - as Markdown or PDF. The PDF is printed offline in
  Chromium with scripts off and every request refused, or as a text PDF when
  Chromium isn't installed.
- **Import from another assistant** - Hermes Agent and OpenClaw data is found
  in its usual folder or picked in the desktop app, with Select all and Clear
  all.
- **Tidier data folder** - start-up removes temporary and splash files
  Row-Bot itself left behind, by exact name pattern and age only.

### Reliability, Security And Privacy Fixes

- **Webhook secrets** - compared in constant time; a workflow whose saved
  secret is empty no longer runs for any caller; the secret can travel in a
  header instead of the address, while existing `?secret=` addresses keep
  working and a request carrying two different secrets runs nothing.
- **No secrets in logs** - MCP server environment values and headers are no
  longer written to `row_bot.log` in plain text.
- **Windows credential storage** - when Credential Manager can't store more
  secrets, keys and sign-ins are saved as Windows-protected (DPAPI) records
  for your user instead of failing; Row-Bot never falls back to plain text.
- **Windows upgrades** - the installer replaces the application's source
  folder, so an upgrade never leaves a removed module behind.
- **Stopping commands on Windows** - Stop ends workspace commands started from
  a source checkout instead of leaving them running.
- **Workflow fixes** - double-encoded characters in new workflows and run
  titles are fixed, and a past one-off schedule no longer fires on save.
- **Approval monitor** - an agent approval that timed out no longer locks the
  database every minute.
- **Windows file locks** - provider settings, the wiki manifest and the
  document index retry while Windows briefly holds a file that was just
  written.
- **OpenCode Go** - requests no longer fail with "missing x-opencode-session":
  Row-Bot now names itself and sends the session id OpenCode Go requires on
  every model route. The id is a private value per conversation, never the
  conversation's own id. OpenCode Zen requests carry the same headers.
- **OpenRouter attribution** - OpenRouter requests, from chat and document
  processing alike, now identify Row-Bot as the app (its website address and
  name, as OpenRouter asks apps to) instead of LangChain, which lets OpenRouter
  show Row-Bot in its public app rankings. No user, prompt or account data is
  added.
- **Dependency security updates** - anyio 4.14.2 (fixing a critical
  advisory), soupsieve 2.10, and image-size 2.0.4 in the client toolchain.

### Testing, CI And Release Pipeline

- **One test pass per pull request** - CI runs the deterministic suite once,
  sharded on Linux, beside static checks, the client checks, a Windows (Python
  3.13) and macOS platform lane and a Chromium browser smoke, with one
  `CI / ci-ok` result; slow tests run nightly.
- **Nightly and weekly runs** - the full suite with slow tests on Linux,
  Windows and macOS, the browser nightly set at desktop and phone sizes, a
  Linux package smoke and the docs reference check; installer verification
  and Firefox and WebKit smokes weekly.
- **Release gate** - a release refuses a commit without a green `CI / ci-ok`,
  runs the nightly suite only if that commit has no green nightly run, and
  each Windows and macOS build install-smokes its own package.
- **Genuine tests only** - a guard fails any deterministic test that reaches
  the network, a missing snapshot fails instead of being recorded, the strict
  app smoke requires `/` to reach the React app, and low-value and
  bookkeeping tests were removed.

### Documentation And Website

- **Public docs for the new app** - the user guide describes the React app,
  with screenshots captured from it, and the generated reference pages read
  the client's settings pages and Home tabs directly.
- **row-bot.ai** - a redesigned landing page with product demos.
- **Developer docs** - `AGENTS.md`, `CONTRIBUTING.md`, the architecture,
  source layout and client platform guides describe the React client, the
  FastAPI server and the new test lanes.

### Upgrade Notes And Breaking Changes

- **NiceGUI is gone** - the old interface and its routes are removed.
  `--legacy-ui` and `--client-v2` are deprecated no-ops that log a warning and
  open the React app. Bookmarks to `/` keep working; addresses that only the
  old interface served open Home.
- **Places that moved** - designs and code folders are conversations with a
  Design or Developer panel (Home's Designer and Developer tabs and the
  separate studios are gone); the Activity Center is replaced by the
  attention indicator, Overview's Needs you and the conversation details card;
  agent profiles live in the sidebar's Agents dialog; Settings › Utilities is
  now Settings › Tools; Remote Access is Settings › Devices & remote access;
  Google is under Accounts; migration is under Data; goals are set in the
  conversation. Old Settings links redirect to the new pages.
- **Memory editing moved** - the memory list, Review queue and editing are in
  Home › Knowledge; Settings › Memory keeps memory on and off, extraction,
  graph health, the wiki vault and Delete all knowledge.
- **Models after upgrading** - a profile that finished setup on an earlier
  version keeps the models it was effectively using: the old presets it ran
  on are written once as its own choices. Values you saved are never changed.
  A new profile chooses its first model in the first run.
- **Developer tools turned on once** - the Developer tool was off by default
  in earlier versions and saved settings kept that default. The first start of
  5.0.0 turns it on once and says so ("Developer tools are now on · Settings ›
  Tools"); if you want it off, turn it off again and it stays off. Its actions
  keep their approval gates.
- **Wiki vault tidy** - the first sync after upgrading adopts existing
  articles in place, under the same names, so Obsidian links keep working.
  Vaults written by pre-release builds with `entity-<hash>.md` names get one
  readable article per memory, and the hashed copies move to
  `raw/.row-bot-retired/hashed-names-<date>/`. Nothing is deleted, and
  hand-edited old articles are left alone and listed for review.
- **Approvals and goals** - new approvals wait until answered (existing
  pending approvals keep their expiry); new goals have no turn limit (existing
  goals keep theirs).
- **Webhook workflows** - a webhook workflow whose saved secret is empty no
  longer runs; save its trigger again to generate a secret. Prefer sending the
  secret in the `X-Row-Bot-Webhook-Secret` header.
- **Hourly connection checks** - Monitor checks connections hourly by default:
  Ollama, the Google, X and GitHub sign-ins, and internet reachability (a
  connection to 1.1.1.1 on port 53). Turning off "Check connections every
  hour" in Monitor stops them, along with the periodic account sign-in checks.
- **Plugins** - marketplace plugins without a checksum in their index can no
  longer be downloaded; a plugin that runs in its own worker and reads "Needs
  preparing" needs Prepare once.
- **Reverse proxies** - the app uses no WebSockets; keep the event stream
  (`/api/v1/events`, `text/event-stream`) unbuffered. The Caddy example drops
  `stream_close_delay`. The old interface's internal routes (`/_nicegui…`,
  `/_media/`, `/api/voice/local`, `/api/client-error`) are gone; scripts use
  the authenticated `/api/v1` API.
- **Dropped features** - plain-text conversation export (Markdown and PDF
  remain), Realtime voice diagnostics, the Designer's zero-state quick
  actions, its separate command palette (⌘K lists design commands) and its
  references list (the conversation's attachments are the references).
- **Running from source** - the app serves the built client from
  `frontend/dist`; build it once with Node.js 24.15 or later and npm 11
  (`npm ci` then `npm run build` in `frontend/`). Installers and Docker images
  already contain the built client.
- **New files in the data folder** - `launcher.lock` (held while Row-Bot runs),
  `system_health.json` (Monitor's kept checks), backup state, and
  `before-restore-<time>` folders after a restore.

### Known Issues And Deferred Work

- **Subscription sign-ins will change** - the ChatGPT subscription sign-in
  will be reworked, and Claude subscription is planned to move to the Claude
  Agent SDK using your own Claude Code sign-in, in later releases; 5.0.0 keeps
  the current sign-ins. Image generation through the ChatGPT subscription is
  not offered, because OpenAI's route for outside apps doesn't support it.
- **Stop and delegated agents** - stopping a turn doesn't stop the delegated
  agents that turn started; stop them from the details card's Agents.
- **No system notification for approvals yet** - a waiting approval shows in
  the app, as a floating notice and in Buddy, but not as an operating-system
  notification when the window isn't focused.
- **Goal cost** - the goal card shows tokens but not cost for pay-per-use
  models.
- **Private GitHub clones** - cloning a private repository in conversation
  with your connected GitHub account comes in a later release.
- **Buddy Hatch** - Hatch doesn't show its model and number of calls before
  generating, and a missing image model gives a generic error; both come with
  the Buddy revamp after this release.
- **Wiki vault recovery folder** - the vault's recovery folder keeps every
  retained version and candidate link; there is no pruning yet.
- **Voice** - Talk shows a generic message for transcription failures such as
  a missing ffmpeg (Dictate names the problem), and voice mode doesn't speak
  the combined answer of an agent orchestration.
- **Smaller items** - renaming a custom endpoint shows it unchecked until its
  next check, and a workflow run that asks for a second approval after an
  approved step can read "running" while it waits.

## v4.9.1 - Optional Computer Use Verification & Calculator Reliability

This patch release builds on v4.9.0 with a focused Computer Use setup fix. A
successful Cua Driver integrity check and diagnostic run now establish
readiness directly, while the visible Calculator launch remains available as
an optional confidence check. This prevents a fresh Windows installation from
being held in an incomplete setup state or raising `Called get_config outside
of a runnable context` when the driver reports Calculator by its canonical
Windows application name.

- **Diagnostics-based readiness** - treats successful managed-runtime or
  reviewed system-Cua diagnostics as the readiness boundary, without requiring
  a separate application launch before Computer Use can be enabled.
- **Optional Calculator verification** - keeps **Test with Calculator
  (optional)** as a secondary settings action for users who want an additional
  visible check, rather than presenting it as a setup or agent-use gate.
- **Canonical Windows app handling** - runs the settings-owned Calculator probe
  under its explicit local-UI approval path, so a returned `Windows Calculator`
  identity cannot fall through to an agent-graph approval interrupt outside an
  active runnable context.
- **Clearer setup recovery** - keeps Check setup as the primary degraded-state
  action and reports a successful optional probe as a test result without
  changing the underlying diagnostic record.
- **Regression and documentation coverage** - adds deterministic coverage for
  managed and system-Cua readiness without an observation marker, canonical
  Calculator identity handling, settings-state actions, and the regenerated
  public reference/search artifacts.

### Breaking Changes And Caveats

- No application-data migration, public CLI change, Cua Driver upgrade, new
  telemetry disclosure, or additional download is introduced by v4.9.1.
- Computer Use remains beta, local-interactive-only, off by default, and gated
  by the existing disclosure, reviewed runtime verification, diagnostics,
  platform permissions, and task-scoped safety policy. The optional Calculator
  probe does not replace an end-to-end task test on the applications a user
  actually intends to automate.

## v4.9.0 - Native Computer Use, Desktop Buddy & Safe Conversation Cleanup

This release builds on v4.8.0 with a rebuilt Browser and native Computer Use
boundary, a real Windows and macOS Buddy desktop overlay, centralized and
race-safe conversation cleanup, and live xAI image-generation capability
discovery. It makes visible automation faster and more truthful about what was
delivered or verified, lets Buddy operate the selected Chat, Developer, or
Designer thread without creating a second conversation, removes complete
thread-owned state without risking repositories or retained project artifacts,
and selects xAI image quality only from model-published combinations without
weakening local-first, approval, credential, screenshot, or typed-value
boundaries.

### Managed Browser And Shared Automation Contracts

- **Dedicated managed Browser service** - moves page ownership, observations,
  policy, history, runtime readiness, action dispatch, and recovery into
  `browser/`, leaving the Browser tool as a provider-neutral adapter rather
  than the owner of one large mutable runtime.
- **Opaque snapshot-bound targets** - retains exact ephemeral Playwright
  handles behind task, context, page, navigation, and snapshot tokens; stale,
  detached, drifted, cross-page, and cross-thread targets fail before an
  action can be dispatched.
- **Bounded semantic observations** - validates at most 1,000 interactive
  handles and 1 MiB before projecting at most 160 controls and 32 KiB, hides
  input values, records received and retained counts, and disposes handles when
  their snapshot expires.
- **Truthful thin receipts** - returns compact receipts for typing and
  non-navigating clicks, one observation for navigation, scrolling, and tab
  changes, and no automatic screenshot, Vision call, fixed sleep, or general
  `networkidle` wait after routine actions.
- **Approval-bound replay** - stages the exact Browser target at the point of
  risk, re-proves only that target after approval, completes the approved
  submit in the same tool invocation, and never lets an approval authorize a
  different element.
- **Exact managed Chromium runtime** - raises Python Playwright to the 1.62
  line, records its matching Chromium revision in an atomic manifest, installs
  only through an explicit Browser install or repair action, validates an
  offline page, and retains the prior known-good runtime for rollback.
- **No startup downloads** - Browser startup, MCP readiness, Designer export,
  conversation PDF export, and normal app launch perform read-only readiness
  checks and never install or repair Chromium implicitly.
- **Bounded launch fallback** - discovers installed Chrome or Edge without
  probe launches and, after one real selected-channel launch failure, falls
  back once only to an already-ready version-matched managed Chromium.
- **Thread-owned pages and recovery** - isolates tabs and popups by task,
  invalidates every owned observation after context or browser loss, performs
  one bounded restart without replaying an uncertain action, and cleans up
  idle or terminal task pages without disturbing active work.
- **Small shared automation vocabulary** - adds immutable observation,
  receipt, error, activity, and no-progress contracts shared by Browser and
  Computer Use while keeping their processes, leases, targets, histories, and
  persistence separate.

### Native Computer Use Reliability And Safety

- **Reviewed Cua Driver 0.20.0** - pins the signed upstream tag and commit,
  full Windows x86-64, Windows ARM64, and macOS universal archives, exact
  executable candidates, and SHA-256 values; Windows uses `mcp` while macOS
  preserves and launches the packaged app with `mcp --direct`.
- **Version-2 telemetry disclosure** - requires the expanded acknowledgement
  introduced after v4.8.0 before the upgraded driver can start. The reviewed
  telemetry is limited to pseudonymous identifiers and bounded product,
  platform, client, operation/outcome, duration/output, aggregate usage,
  permission, and lifecycle categories; tagged event builders exclude prompts,
  arguments/results, typed text, screenshots, accessibility trees, app/window
  names, URLs, paths, raw configuration values, and raw errors.
- **Function-first native actions** - keeps one flat provider-neutral schema
  for launch, capture, click, double-click, right-click, literal caret `type`,
  exact whole-value `replace_text`, key/hotkey, scroll, drag, menu invocation,
  state verification, and bounded wait behavior.
- **Direct semantic editing** - token-bound typing dispatches the issued
  current token after explicit disabled, read-only, secure, protected, and
  structural checks; combo boxes, grid/data cells, documents, and unknown
  interactive roles can reach the reviewed driver without hidden selection,
  clearing, clicking, or recapture steps.
- **One bounded foreground rung** - starts with background-safe delivery where
  supported and permits at most one same-action foreground attempt after an
  explicit driver refusal, with no separate focus action, effect replay, or
  silent switch to coordinates, Browser, shell, clipboard, or another engine.
- **Selected and document-aware projection** - keeps the fixed 80-element and
  12 KiB model envelope while preserving selected items and a bounded quota of
  document, grid, and actionable controls that would otherwise be crowded out
  by application chrome.
- **Exact semantic filtering** - can expose one omitted control by normalized
  label, role, and value prefix without coordinate guessing, refuses ambiguous
  matches, and keeps the full validated element set ephemeral and unavailable
  to stale model tokens.
- **Current application identity** - normalizes packaged and native app
  identities, prefers the unique active or visible matching window, preserves
  genuine ambiguity, and keeps platform identifiers such as AUMIDs out of
  model output, approvals, and logs.
- **Action-specific receipts** - separates dispatch, native delivery, visual
  change, and exact-value verification. An accepted but unverified action stays
  useful and does not create a pending-mutation latch, completion ledger,
  automatic replay, or final-answer override.
- **Bounded verification** - default click, type, key, scroll, and replacement
  actions make no hidden capture; optional replacement readback or visual
  checking uses at most one fresh capture and never treats a changed screen or
  free-form Vision prose as proof of the requested outcome.
- **Safer stale and no-progress recovery** - allows one same-target refresh and
  one same-action retry only when the structured receipt permits it, keeps
  candidate lists current, handles scroll and drag foreground delivery, and
  recommends Take over after the bounded route is exhausted.
- **Privacy-safe advisory scanning** - narrows prompt-injection detection to
  explicit role or hijacking signals, reports only bounded advisory categories,
  and does not turn ordinary UI text into an authorization decision or a hard
  action failure.
- **Permission and lifecycle recovery** - attributes macOS Accessibility and
  Screen Recording to the packaged Row-Bot host, preserves the Cua app bundle,
  links to the correct panes, and cleans up the private client and exclusive
  lease on Stop, thread deletion, disablement, uninstall, and app shutdown.
- **Tool-owned workflow guidance** - adds the twenty-third bundled tool guide
  for exact Browser-versus-Computer routing, current-generation targets,
  same-family recovery, foreground escalation, non-replayable mutations, and
  honest receipt interpretation.

### Buddy Desktop Overlay

- **Drag-to-undock companion** - replaces the old floating-window behavior
  with a native Windows and macOS overlay that tears off from the sidebar,
  stays on top, supports multi-monitor and negative-coordinate placement, and
  can be repositioned by its header.
- **One canonical placement model** - migrates legacy visibility and floating
  settings into docked or desktop placement plus visible and collapsed state,
  keeps old mirrors compatible, and returns Buddy to the dock on a new app
  launch without reviving a saved hidden preference.
- **Selected-thread messaging** - sends to the named Chat, Developer, or
  Designer conversation with its existing model, tools, approval mode, and
  surface context; sending with no selected thread creates one normal Chat
  conversation.
- **Draft and turn continuity** - shares each thread's saved draft with the
  full composer, captures the selected thread and surface when Send is pressed,
  never retargets an in-flight request after a UI selection change, and never
  adds implicit screenshots or attachments.
- **Live progress and scoped Stop** - projects current progress before tokens,
  the latest plain-text answer afterward, and sanitized errors without starting
  another turn; Stop cancels only the active generation for the selected
  thread.
- **Approval handoff** - resolves well-described simple approvals directly in
  the overlay, routes complex or incomplete approvals to the full thread, and
  synchronizes pending approval dialogs between Buddy and the main UI without
  permitting a stale or cross-thread decision.
- **Focus hand-back** - tracks only the last external foreground application,
  excludes Row-Bot windows, restores a minimized window once when needed, and
  makes one non-retrying activation attempt before the overlay sends.
- **Recoverable native lifecycle** - hides the main window instead of quitting
  while Buddy is torn off, exposes Open full thread, Collapse or Expand, Dock,
  and Hide actions, and adds tray recovery for both the overlay and the main
  window.
- **Compact visual polish** - uses an opaque fixed rectangular layout, three
  direct action buttons plus a menu, stable flex sizing, compact status bubbles,
  softened approval motion, state crossfades, and quieter idle-video replay.
- **Reliable terminal drag gesture** - prevents native snapshot interception,
  stale dock geometry, and window-local drag coordinates from turning one
  docked drag into duplicate, cancelled, or wrongly positioned gestures.

### Conversation Cleanup And Bulk Selection

- **Central deletion service** - replaces scattered thread deletion paths with
  one idempotent service for Chat, Designer, Developer, workflow, channel, and
  Agent-owned state, including metadata, checkpoints, writes, drafts, media,
  summaries, activation state, approvals, notifications, and cached UI state.
- **Race-safe producer cancellation** - marks a conversation as deleting,
  stops generation and active child Agents, blocks late checkpoint, event,
  media, draft, summary, and child-start writes, and keeps the guard until any
  in-flight producer has finalized.
- **Recursive Agent cleanup** - removes direct and nested child conversations,
  approvals, events, edges, locks, and runs while preventing a child-creation
  race from recreating state after its parent is gone.
- **Preserved workflow audits** - removes queued and thread-owned pipeline
  state while retaining workflow and run audit records with deleted thread,
  approval, message, and channel links scrubbed.
- **Designer ownership rules** - deleting a conversation detaches it while
  retaining the design; deleting the design removes its assets, history,
  published copy, cached session, and every linked conversation.
- **Developer recovery rules** - never deletes the real repository or selected
  folder, removes only safe clean managed worktrees, and retains dirty
  worktrees or sandboxes with unimported changes as explicit recovery
  workspaces.
- **Path-safe cleanup and repair** - rejects managed-path escapes and root
  deletion, removes only provable idle orphan artifacts and stale temporary
  files, and performs thresholded SQLite compaction when meaningful space can
  be reclaimed.
- **Accurate conversation library** - hides Agent child conversations, removes
  the obsolete Agents filter, assigns each user-managed conversation to one of
  Chat, Designer, Code, or Workflow, and reconciles visible counts from the
  same canonical dataset.
- **Filter-aware Select all** - selects or clears every item in the active
  filter without disturbing selections from another filter, keeps checkbox and
  destructive-target state synchronized, and includes collapsed Code rows
  while excluding hidden children.
- **Responsive bulk deletion** - paints a persistent progress dialog before
  offloading cleanup from the UI event loop, awaits asynchronous confirmation
  callbacks, always removes progress on failure, and reports retained recovery
  workspaces or partial failures.

### xAI Image Capability Discovery

- **Live image-model discovery** - queries xAI's `/image-generation-models`
  catalog alongside its general and language catalogs for both API-key and xAI
  OAuth providers, allowing newly advertised media models to enter the normal
  provider catalog without a model-name-only guess.
- **Generation-parameter metadata** - normalizes published quality and
  resolution options, defaults, and valid combinations into the shared model
  capability snapshot and preserves them through OAuth and catalog caches.
- **Capability-aware request planning** - sends xAI quality and resolution only
  when the selected model published a complete valid combination, chooses the
  highest supported tier for a High request, and otherwise uses provider
  defaults with a clear result note instead of inventing an unsupported pair.
- **Safer long-running media calls** - separates connect, pool, write,
  generation-read, and download-read timeouts, gives image generation up to ten
  minutes, refreshes OAuth once after a 401, and never retries an uncertain
  timed-out generation request.
- **Provider-contract coverage** - extends model serialization, capability
  resolution, media-model classification, API-key discovery, OAuth cache
  restoration, generation, editing, timeout, and download tests for the new
  metadata path.

### Cross-Surface Reliability, Documentation And Validation

- **Generation-wide Stop semantics** - wakes queued work, closes matching
  approvals, stops generation-linked child Agents, cancels Browser, Computer,
  shell, and Buddy activity for the selected generation, and prevents a stale
  approval callback from resuming work after Stop.
- **Approval synchronization** - lets the full UI display an approval raised
  from Buddy, hands modal ownership between connected local UI clients, and
  keeps unrelated thread or generation approvals isolated.
- **Managed export rendering** - uses the exact reviewed Chromium runtime for
  Unicode and Markdown-aware conversation PDFs plus Designer PDF, PNG, and PPTX
  rendering, with deterministic load completion instead of an unbounded
  network-idle wait.
- **PowerShell result accuracy** - treats an emitted PowerShell error record as
  failure even when a later statement succeeds, retains native nonzero exit
  codes, preserves successful warnings and persistent working directories, and
  releases shell locks after cancellation or detached launch.
- **Stable tool-guide prompting** - discovers guides from the effective active
  tool set, injects them into a stable prompt section for provider cache reuse,
  and preserves the compact custom-endpoint policy that omits all skills and
  guides at context windows of 32,768 tokens or less.
- **Safer compact tool traces** - groups Browser and Computer activity without
  exposing private JSON, renders structured failures truthfully, settles
  automatic skill loads into bounded plain labels, and keeps transcript export
  free of hidden activation metadata.
- **Protected documentation capture** - suppresses model-settings writes during
  authorized real-data screenshot capture, refreshes Buddy and Computer Use
  public guides and screenshots, and republishes generated reference and
  searchable site artifacts.
- **Changed-lane completeness** - makes the test matrix include committed
  branch changes, current working-tree edits, and untracked files so local and
  CI changed-source selection cannot silently omit new release work.
- **Deterministic architecture coverage** - adds shared automation contracts,
  managed Browser subsystem tests, extensive Computer Use action, privacy,
  targeting, focus, performance, and driver-verdict coverage, Buddy overlay
  and drag fixtures, thread cleanup and bulk-selection coverage, export and
  cancellation tests, and updated source-to-test ownership.

### Breaking Changes And Caveats

- No public CLI break or mandatory application-data migration is introduced by
  v4.9.0. Legacy Buddy settings migrate in place, and existing conversations,
  designs, repositories, workflows, and provider credentials remain local.
- Existing Computer Use installations from v4.8.0 use Cua Driver 0.7.1 and the
  version-1 disclosure. They must install or repair the reviewed 0.20.0 full
  archive and accept the expanded version-2 disclosure before Computer Use can
  start; no driver download occurs during ordinary startup or readiness checks.
- Browser Automation now requires the Chromium revision matching the installed
  Playwright 1.62.x package. A mismatched or missing managed runtime fails
  closed and must be installed or repaired explicitly; an already installed
  supported Chrome or Edge channel can still be selected.
- Conversation and design deletion remain irreversible and approval-gated.
  Dirty Developer worktrees, real repositories, selected source folders, and
  sandboxes with unimported changes are retained rather than deleted; workflow
  audit rows remain with sensitive live links removed.
- The Buddy desktop overlay requires the native Windows or macOS app. Linux,
  server/browser mode, compact mobile presentation, and remote browsers keep
  Buddy docked inside Row-Bot.
- Computer Use remains beta, local-interactive-only, off by default, and
  unavailable to schedules, channels, background workflows, child Agents,
  plugins, external MCP callers, mobile clients, and headless/server sessions.
  Browser and Computer remain separate engines and never silently substitute
  for one another after a structured refusal.

## v4.8.0 - Reasoning Controls, Context Safety & Native OpenCode Discovery

This release builds on v4.7.1 with provider-aware reasoning controls, safer
context-capacity handling, more resilient rolling compaction, native OpenCode
gateway discovery, and a responsive desktop composer. It lets each chat keep
an exact model-specific reasoning choice, prevents custom endpoints from
silently inheriting an invented context window, recovers more long
conversations without a compaction failure loop, discovers newly listed
OpenCode models with their real transport metadata, and strengthens Google,
Anthropic-routed, mobile, and streaming compatibility without weakening
local-first, approval, credential, or transcript boundaries.

### Provider-Aware Reasoning Controls

- **Exact model controls** - adds Provider default, supported effort levels,
  thinking On or Off, and bounded token-budget choices only when the active
  provider-qualified model exposes an actionable capability.
- **Thread-and-model persistence** - stores reasoning selections locally for
  one thread and one canonical model reference, restores a valid selection
  when that model is revisited, and does not leak it into another chat or an
  incompatible model.
- **Desktop and mobile access** - adds a Thinking picker beside the desktop
  model control, exposes the same choices inside mobile Chat controls, and
  shares the behavior with normal Chat, Designer Studio, and Developer Studio.
- **Slash and channel control** - adds `/reasoning` to Chat and Telegram,
  Discord, Slack, WhatsApp, and SMS conversations; the bare desktop or mobile
  command opens the visible control while explicit effort, toggle, budget, and
  default arguments are validated against the active model.
- **Provider-native requests** - maps supported selections to OpenAI and Codex,
  Anthropic and Claude Subscription, Google, xAI, Ollama and Ollama Cloud,
  OpenRouter, OpenCode, and compatible-endpoint request formats without
  applying a provider-wide guess to an unknown model.
- **Custom endpoint controls** - extends Custom/Self-hosted provider settings
  with reasoning Auto, On, or Off behavior, optional thinking budgets,
  returned-reasoning preservation, explicit replay capability, and advanced
  request JSON for endpoints that require compatibility tuning.
- **Separate thinking presentation** - streams returned reasoning separately
  from the final answer and retains it as a collapsed Thinking section when
  the provider returns replayable content.
- **One safe compatibility fallback** - when a provider rejects a valid-looking
  explicit reasoning option before producing output, retries once with
  Provider default, clears only that rejected model selection, and shows a
  local notice; authentication, rate-limit, timeout, cancellation, server, and
  mid-stream failures are not silently replayed.
- **Single stream callback path** - isolates callbacks inside the reasoning
  fallback wrapper so normal and fallback streaming cannot duplicate visible
  tokens, tool events, or completion callbacks.

### Context Capacity And Compaction Recovery

- **Custom endpoint capacity ownership** - treats every Custom/Self-hosted
  endpoint as server-managed even when it runs locally, uses only detected or
  manually declared model capacity in Auto, and no longer presents the generic
  remote 128K application fallback as evidence about a custom server.
- **Fail-closed unknown custom context** - keeps a custom model unavailable
  when Row-Bot cannot determine its context window and no cap is set, with
  guidance to refresh or probe the endpoint, declare its native limit, choose
  a verified Custom cap, or select another model.
- **Exact advanced context values** - adds validated Custom context entries
  from 16,384 through 4,194,304 tokens for local and provider models while
  retaining the common 16K through 1M presets and preserving exact saved
  values across the context-policy v3 migration.
- **64K local Auto target** - raises the recommended Ollama Auto request from
  32K to 65,536 tokens, still capped by known native metadata or the observed
  loaded allocation; a fixed 32K choice remains available for smaller-memory
  or reduced-tool configurations.
- **Server-safe request behavior** - treats the app setting as a planning cap,
  not permission to reconfigure the server, and stops sending the undocumented
  `n_ctx` chat-completions field to llama.cpp; server context remains a startup
  setting such as `--ctx-size`.
- **Model-scoped endpoint probes** - records which model a Custom endpoint
  probe tested and applies chat, tool-round-trip, streaming, and context
  evidence only to that model, preventing a successful sibling model from
  promoting or changing transport behavior for an untested one.
- **Readiness aligned with evidence** - promotes a probed custom model to Agent
  mode only after a successful tool round trip, keeps verified chat-only models
  in Chat Only, blocks failed chat probes, and preserves the minimum context
  floor even after a successful tool probe.
- **Fixed-envelope preflight** - measures the non-compactable system prompt and
  bound tool schemas before attempting rolling compaction and produces an exact
  estimated-versus-usable token error when the selected context cannot fit
  them.
- **Newest-turn recovery** - when retaining two recent groups cannot create
  enough slack, safely ages one more complete atomic group while keeping the
  newest group intact, including tool-call and tool-result pairs.
- **Exact rebuild fallback** - validates the rebuilt prompt before persistence,
  makes one additional bounded summary pass when necessary, and saves only the
  final successful summary state so an oversized intermediate result cannot
  trap the unchanged conversation in a repeated failure loop.
- **Private failure diagnostics** - logs bounded known compaction reasons while
  reducing unexpected exceptions to their class name, keeping transcript and
  provider text out of warning logs.

### Native OpenCode Gateway Discovery

- **Live gateway intersection** - refreshes the OpenCode Zen and OpenCode Go
  `/models` catalogs and intersects each gateway's actual availability with
  the public native routing metadata used by OpenCode.
- **Per-model transport routing** - derives OpenAI Chat, OpenAI Responses,
  Anthropic Messages, or Google GenAI transport from explicit model or provider
  SDK metadata instead of relying only on a maintained model-name classifier.
- **Richer model metadata** - persists provider-qualified display names,
  context windows, input and output modalities, tool calling, streaming, and
  reasoning capability so newly listed supported models can flow through the
  catalog, readiness checks, context policy, and runtime after refresh.
- **Google gateway support** - enables OpenCode models routed through Google
  GenAI with the gateway's v1 endpoint and provider-native reasoning request
  mapping.
- **Durable dynamic routes** - restores cached OpenCode route metadata after a
  restart, retains the legacy static classifier for older cache rows, and fails
  closed with a sanitized diagnostic when a cached or newly advertised native
  protocol is unsupported.
- **Failure-safe refreshes** - coalesces the shared native-registry request
  across a full provider refresh, preserves the last known good gateway rows on
  network or registry failure, uses the static catalog only for a cold failed
  refresh, clears stale rows after a valid empty gateway response, and keeps
  Zen and Go caches isolated.

### Composer And Provider Compatibility

- **Responsive desktop composer** - uses component-width breakpoints to compact
  Model, Thinking, and Approval labels progressively while keeping each icon,
  picker, tooltip, keyboard target, and accessible state available.
- **Compact secondary controls** - collapses active Skill chips into a counted
  Skills button, shortens the context meter without losing its threshold or
  tooltip, moves transient voice status above the toolbar, and gives Send and
  Stop one stable action slot so controls do not wrap or jump.
- **Clearer desktop invitation** - updates desktop Chat, Designer, and Developer
  composer copy to “Do anything…” while retaining the compact mobile wording.
- **Google adapter modernization** - moves to the consolidated
  `langchain-google-genai` 4.x adapter and `langchain-core` 1.6 line, removes
  the retired `google-ai-generativelanguage` runtime dependency, and updates
  effective tool-schema inspection for the new SDK declarations.
- **Google feature preservation** - verifies typed array and union tool schemas,
  streaming, multimodal input, thought-signature replay, reasoning defaults,
  and asynchronous cancellation through the consolidated adapter.
- **Routed Claude history repair** - recognizes Claude routes through OpenRouter
  and Requesty, consolidates late system messages for Anthropic Messages, keeps
  tool-call/result groups valid, and leaves the durable checkpoint transcript
  unchanged.
- **Google history repair** - normalizes replayable Google reasoning or thinking
  blocks and drops private incompatible blocks only in the provider-facing copy
  so switching from another transport cannot fail before the Google request.
- **Awaited mobile submission** - keeps mobile send handling inside the UI
  callback lifecycle instead of spawning an untracked task, improving error
  propagation and deterministic command behavior.

### Documentation, Dependencies And Release Validation

- **Reasoning user guide** - adds a dedicated public Reasoning Controls page,
  navigation, provider/settings links, `/reasoning` examples, persistence and
  fallback behavior, privacy guidance, and troubleshooting, then regenerates
  the searchable documentation artifacts.
- **Context documentation sync** - updates generated settings references and
  published pages for the 64K local Auto target, exact custom values, custom
  server capacity semantics, and model-scoped endpoint evidence.
- **Post-4.7.1 site completion** - aligns the already published landing-page
  downloads and contracts with v4.7.1 before the v4.8 documentation work.
- **Provider and agent coverage** - adds deterministic coverage for reasoning
  capability resolution, persistence, commands, transport payloads, fallback
  classification, duplicate callback prevention, custom endpoint context and
  probe isolation, fixed-envelope failures, compaction fallback, and dynamic
  OpenCode refresh-to-runtime behavior.
- **UI and compatibility coverage** - adds responsive desktop composer,
  accessible compact-control, context-meter, mobile reasoning, Google adapter,
  routed-Claude normalization, tool-schema, Gmail, Goal, Requesty, and
  cancellation contracts, and updates source-to-test ownership for the new
  provider modules.

### Breaking Changes And Caveats

- No application data migration or public CLI break is introduced by v4.8.0;
  model and thread settings migrate in place.
- Existing local Auto context settings now target 64K instead of 32K and can
  therefore use more Ollama memory. Select a fixed 32K context if the larger
  allocation is unsuitable for the machine or model.
- A Custom/Self-hosted model with unknown native context no longer inherits a
  generic fallback. Refresh or probe it, declare the server's native limit, or
  set a verified Custom cap before use.
- A Custom server context cap limits Row-Bot's planning and requests; it does
  not change the server's loaded allocation. Configure llama.cpp, vLLM,
  SGLang, LM Studio, or another server independently.
- Reasoning options, latency, token use, and billing are model- and
  provider-specific. Provider default remains the compatibility choice, and
  reasoning replay for a custom endpoint should be enabled only when that
  endpoint's format and trust boundary are understood.
- OpenCode catalog refresh now consults both the selected gateway and the
  public native routing registry. A failed refresh preserves the last known
  good rows or uses the bundled static fallback on a cold cache.

## v4.7.1 - Agent Recovery, Local Voice Options & Runtime Reliability

This patch release builds on v4.7.0 with focused agent-orchestration,
local-voice, channel-startup, model-readiness, memory-cache, and release-
validation fixes. It lets parallel child Agents work in explicitly assigned
local folders, restores interrupted parents safely after detached shell work,
adds an explicit offline SenseVoice transcription option, makes Telegram and
remote-access startup degrade cleanly, trusts Ollama's native tool-capability
metadata, and hardens Docker smoke diagnostics without weakening local-first,
approval, or credential boundaries.

### Agent Workspaces, Shell Completion And Restart Recovery

- **Folder-scoped child workspaces** - adds `developer_workspace_path` to
  `delegate_work`, registers an existing local folder as the child's Developer
  workspace, rejects missing paths and conflicting workspace-id/path inputs,
  and keeps the assignment scoped to that child run.
- **Independent parallel writers** - keys write ownership to each assigned
  Developer workspace so child Agents in distinct folders can edit
  concurrently while children assigned to the same folder still serialize.
- **Durable first-delegation state** - records the original parent's safe
  configurable runtime fields, enabled tools, model, approval mode, and
  delivery context when asynchronous orchestration begins, excluding
  non-serializable internal graph callbacks.
- **Checkpoint-safe parent repair** - closes only unanswered tool calls after
  an app restart, marks them as interrupted rather than replaying them, and
  resumes the original parent from its saved checkpoint when retained required
  child results are ready.
- **Legacy recovery compatibility** - can wake and complete an interrupted v2
  parent whose children already finished even when older orchestration rows do
  not contain the newly persisted continuation snapshot.
- **Detached-process completion** - captures owned subprocess output in
  temporary files so a deliberately detached descendant cannot keep inherited
  stdout or stderr pipes open and indefinitely block its parent Agent or shell
  workspace lock.
- **Bounded cancellation and timeout drain** - preserves partial output and
  cancellation status, terminates the owned process tree, and avoids a second
  unbounded `communicate()` wait after timeout.

### Optional Local SenseVoice Transcription

- **FunASR / SenseVoice choice** - adds SenseVoice Small as a selectable local
  speech-to-text model for Talk and Dictation alongside faster-whisper, with
  the selected local model applied consistently when either voice mode starts.
- **Explicit installation only** - keeps readiness checks, startup, and normal
  transcription cache-only; the approximately 940 MB ModelScope snapshot is
  downloaded only from the Voice settings action.
- **Verified offline snapshot** - accepts only a complete model inside
  Row-Bot's SenseVoice cache, persists the verified path across restarts, runs
  CPU inference against that local path, and disables FunASR update checks.
- **Recoverable status and setup** - distinguishes unsupported platforms,
  missing packages, missing model data, and invalid snapshots; exposes clear
  install or reinstall guidance without making the model appear ready early.
- **Transparent network boundary** - discloses the ModelScope download, model
  size, license, and SDK user-agent before installation; no audio, prompts, or
  usage data are sent, and regular transcription remains offline.
- **Platform guard** - keeps SenseVoice unavailable on Intel macOS, where the
  matching CPU PyTorch and Torchaudio wheels are not published, while leaving
  local Whisper available.

### Telegram, Tunnel And Startup Resilience

- **Retryable Telegram initialization** - retries one transient Telegram
  network failure and gives polling one bootstrap retry without looping on an
  invalid token.
- **Clean failed-start recovery** - shuts down every partially initialized
  Telegram component best-effort, clears global lifecycle state, surfaces a
  safe actionable invalid-token error, and permits a fresh start afterwards.
- **Non-blocking command registration** - starts polling before registering
  the BotFather command menu so a registration failure cannot take a working
  bot offline.
- **Responsive tunnel auto-start** - shows an explicit startup stage and moves
  main-app tunnel creation off the UI event loop so slow tunnel setup does not
  freeze the startup experience.
- **Reliable splash completion** - treats the `/readyz` HTTP success status as
  the readiness contract instead of requiring a JSON body that the public
  readiness boundary does not promise.
- **Credential-safe channel diagnostics** - records only the channel name and
  exception type for manual start failures while preserving the existing
  user-facing error notification.

### Ollama Readiness And Docker Release Validation

- **Native Ollama capabilities** - consumes the daemon-reported
  `capabilities` list when available, allowing new or unknown model families
  that advertise `tools` to enter Agent mode without an unnecessary live
  round-trip probe.
- **Authoritative negative detection** - does not mark a familiar family as
  tool-capable when Ollama explicitly omits `tools`; an explicit boolean
  capability remains highest priority and the maintained family table remains
  the fallback only when native metadata is absent.
- **Stable container readiness** - requires two consecutive successful
  `/healthz` and `/readyz` samples and gives every functional Docker smoke
  request a configurable timeout.
- **Safe transient HTTP retry** - retries short-lived transport failures only
  for idempotent GET checks after restarts or recreation and never replays
  invitation claims, refreshes, or other POST operations.
- **Actionable secret-safe failures** - reports the failed stage, HTTP method,
  path, and exception type, then emits bounded container state and log-tail
  diagnostics with exact smoke-owned invitation, session, and encryption
  values redacted.

### Memory, Dependencies And Public Documentation

- **Consistent embedding snapshots** - applies the same GGUF, ONNX, and
  OpenVINO ignore filters during cache-only local-embedding lookup as during
  explicit download, preventing a valid cached snapshot from being
  misidentified or resolved differently.
- **Voice runtime dependency verification** - adds FunASR, ModelScope,
  matching CPU PyTorch/Torchaudio packages, lockfile coverage, installer export
  coverage, and platform-aware import verification to the voice and all extras.
- **Security dependency cleanup** - updates the Python, documentation-site,
  and WhatsApp bridge resolutions, upgrades the supported arXiv,
  Hugging Face/Transformers, and pytest lines, pins vulnerable documentation
  transitive packages where compatible, and narrows OSV exceptions to the
  remaining reviewed packages without compatible fixes.
- **4.7 public-site alignment** - updates the post-tag landing, Features, and
  Architecture pages and their contracts to the v4.7.0 downloads, metadata,
  cache revisions, progressive capability loading, context management, and
  trusted-address descriptions.
- **README voice disclosure** - documents the SenseVoice option, explicit
  ModelScope download, offline inference boundary, Intel macOS limitation, and
  FunASR acknowledgement.
- **4.7.1 release documentation** - updates the full README and architecture
  reference, public Voice, Remote Access, Agents, Developer, Channels, Ollama,
  and Docker guides, generated reference/search artifacts, installer build
  notes, marketing support pages, and release-version metadata while leaving
  the separately staged landing `index.html` unchanged.

### Tests And Release Validation

- **Agent recovery coverage** - verifies folder registration, invalid workspace
  inputs, independent writer locks, first-delegation snapshots, orphan-only
  checkpoint repair, terminal-child parent wakeup, detached descendants,
  bounded timeout cleanup, cancellation output, and shell lock release.
- **Voice coverage** - verifies no-download startup and transcription,
  explicit snapshot installation, persisted and contained model paths,
  incomplete-cache recovery, package/platform status, catalog readiness,
  Talk/Dictation selection, dependency metadata, and settings disclosures.
- **Telegram lifecycle coverage** - verifies one-retry success, exhausted
  network cleanup, invalid-token handling, non-fatal command registration, and
  a clean restart after partial initialization failure.
- **Provider and Docker coverage** - verifies Ollama native positive, negative,
  and explicit-override precedence plus Docker readiness stability, GET-only
  retries, POST no-replay, functional request deadlines, bounded diagnostics,
  and credential redaction.
- **Documentation contracts** - verifies the staged v4.7.1 support-page
  downloads and metadata alongside the unchanged v4.7.0 landing page,
  evergreen feature inventory, generated references, architecture copy,
  internal links, responsive fallbacks, and analytics boundaries.

### Breaking Changes And Caveats

- No application data migration or public CLI break is introduced by v4.7.1.
- SenseVoice requires an explicit approximately 940 MB ModelScope download and
  is not supported on Intel macOS. Local Whisper remains the default and the
  fallback local transcription path.
- Separate `developer_workspace_path` folders permit independent child writer
  locks; changing only a shell working directory does not. Existing folders
  are registered, never created implicitly, and the same folder still permits
  only one child writer at a time.
- A detached command is considered complete when the directly launched process
  exits. Row-Bot does not adopt or later cancel an intentionally detached
  descendant that has left the owned process group.
- Docker smoke transport retries remain deliberately limited to GET requests;
  non-idempotent access and session operations fail without replay.
- The remaining temporary OSV exceptions cover only reviewed dependency
  versions without a compatible fixed line and expire on September 30, 2026.

## v4.7.0 - Progressive Capabilities, Context Management & Trusted Access

This release builds on v4.6.0 with a prompt-efficiency, long-conversation,
remote-access, and runtime-reliability pass. It discovers enabled external
tools and task-specific skills only when they are relevant, meters the complete
next model input and safely compacts older context, lets owners manage exact
trusted browser addresses without weakening managed deployment policy, and
hardens provider catalogs, OpenAI-compatible streams, chat traces, public
documentation, and deterministic validation around those changes.

### Progressive Tool And Skill Discovery

- **Auto capability loading** - keeps core tools allowed by the active Agent
  Profile directly available while enabled MCP, plugin, Custom Tool, and
  channel capabilities remain searchable until a request needs them.
- **Deterministic local search** - ranks authorized capability metadata across
  names, aliases, sources, descriptions, tags, and parameter names without a
  provider call, caps returned matches, and keeps stable ordering.
- **Exact external invocation** - returns the effective target schema, validates
  arguments again before dispatch, preserves the real integration identity in
  live and reopened traces, and never turns search into authorization.
- **Unchanged safety boundaries** - preserves profile filtering, tool
  enablement, provider compatibility, approvals, prompt-injection handling,
  execution budgets, cancellation, and workspace policy for discovered tools.
- **Bounded capability manifests** - sanitizes untrusted catalog metadata,
  omits instruction-like descriptions, rejects core, bridge, and ambiguous
  external name collisions, and degrades oversized manifests without flooding
  the model context.
- **Progressive skill loading** - searches enabled manual and plugin skills,
  activates the selected instructions for the current task, safely confines
  optional UTF-8 references to the skill root, and displays one compact
  **Using _skill_** receipt plus an active-skill chip.
- **Durable task scope** - restores automatically selected skills when a task is
  reopened, retains at most five automatic selections per task, treats a repeat
  load as a no-op, and keeps pinned skills under their existing manual control.
- **Parent and child isolation** - gives every child Agent its own skill state,
  profile, tool allow-list, approval mode, workspace, and execution budget;
  skill instructions cannot grant a denied tool or enable delegation.
- **Tools settings and compatibility** - adds **Settings → Tools → Capability
  loading**, makes **Auto-select external tools** the recommended mode, keeps
  **Load all external tools** for eager compatibility, and moves the former
  Search settings surface into Tools.

### Context Window Meter And Rolling Compaction

- The desktop composer now shows an event-driven estimate of the complete next
  model input, including system prompts, images, and bound tool schemas. Mobile
  keeps the narrower composer and shows only durable compaction status rows.
- Agent Mode, tool-loop calls, resumes, and Chat Only share token accounting and
  bounded rolling compaction. Older history is summarized as untrusted reference
  data while recent complete turns and tool-call/result groups remain intact.
- Context settings migrate to policy version 2. The historical local 32K value
  becomes Auto (still requesting 32K, capped by native/observed Ollama capacity),
  and the historical provider 128K value becomes Auto. Because an old explicit
  128K selection cannot be distinguished from the former default, restore it via
  **Settings → Models → Advanced context → Provider context override** if needed.
- Successful compaction produces one durable presentation-only timeline notice
  and, for channel-originated turns, one separately claimed channel notice.
  Context events never enter model prompts, summaries, or token accounting.
- **Capacity-aware policy** - resolves provider metadata, maintained limits,
  local requested and observed Ollama allocations, and custom-endpoint
  overrides; an unknown remote model uses a disclosed 128K application fallback
  for metering and compaction authority rather than claiming provider metadata.
- **Safe headroom** - reserves input space according to combined-window versus
  input-only provider semantics and begins compaction at 75 percent of the
  effective context limit.
- **Recent-turn integrity** - compacts complete older user-led groups while
  retaining at least two recent complete turns and intact tool-call/result
  groups, and marks the rolling summary as untrusted historical reference data
  subordinate to the newest raw user instruction.
- **Durable concurrency and recovery** - validates checkpoint revisions and
  boundary digests, saves summaries with compare-and-swap, accepts a valid
  concurrent winner, bounds compactor input and output, honors stop requests,
  and fails safely when sufficient context slack cannot be created.
- **Overflow diagnostics** - remembers when a model exceeds its reported
  capacity during the session and asks for a different model or reviewed
  context override instead of repeatedly sending the same oversized input.

### Trusted Remote Addresses And Invitations

- **Durable trusted addresses** - lets an authenticated owner add one exact
  HTTP or HTTPS origin in Remote Access settings, saves it in
  `access_routes.json`, applies Host/origin admission immediately, and creates
  an origin-bound invitation without a restart.
- **Visible lifecycle controls** - lists saved addresses after restart, includes
  them in the invitation route selector, and removes one only after confirmation;
  new HTTP and WebSocket traffic through a removed address is rejected at once.
- **Strict origin validation** - accepts an exact scheme, host, and optional
  port while rejecting credentials, paths, queries, fragments, wildcards,
  malformed ports, and non-HTTP(S) schemes.
- **Managed deployment ownership** - shows `ROW_BOT_PUBLIC_ORIGINS` entries as
  externally managed and makes add/remove controls read-only when
  `ROW_BOT_ALLOWED_HOSTS` owns Host admission, so UI state cannot override
  explicit operator policy.
- **No implied network provisioning** - makes clear that trusting an address
  does not perform DNS or reachability checks, provision TLS, configure a proxy
  or firewall, or change Row-Bot's listen address; HTTP remains unencrypted.
- **Restored custom routes** - repairs invitation creation for exact
  operator-configured browser-facing origins and revalidates the route inventory
  at creation time so stale or unavailable selections are refused.
- **Assigned-interface discovery** - offers usable unicast addresses actually
  assigned to the computer even when they are outside RFC-private ranges, while
  excluding loopback, link-local, unspecified, and multicast addresses.
- **Exposure-specific guidance** - gives non-private interface addresses a
  stronger warning about possible external routing, firewalls, plaintext HTTP,
  and the safer HTTPS or Tailscale alternatives.

### Provider, Streaming And Chat Reliability

- **Provider-scoped catalog credentials** - refreshes OpenAI, Ollama Cloud,
  OpenRouter, Requesty, Anthropic, Google, xAI, MiniMax, OpenCode, and Atlas
  Cloud catalogs through the provider auth store, so a key saved only in
  Settings immediately populates provider-qualified model rows without a
  legacy environment-key mirror.
- **Long-response timeout policy** - gives OpenAI-compatible requests separate
  10-second connect/pool, 120-second write, and 900-second read-inactivity
  limits. `ROW_BOT_OPENAI_COMPATIBLE_READ_TIMEOUT` accepts a positive seconds
  override and falls back safely when invalid.
- **Safe pre-stream retry** - retries a timeout or remote-protocol failure once
  only when no stream event has been emitted, never replays partial output, and
  checks cancellation before retrying.
- **Quieter tool traces** - makes collapsed live and reopened tool rows smaller,
  lighter, and less visually dominant while preserving full result content and
  success/failure state inside their expansions.

### Public Website And Documentation

- **Stable release alignment** - finishes the public 4.6.0 metadata, downloads,
  Linux command, cache revisions, structured data, fallbacks, and cross-page
  navigation that landed immediately after the 4.6.0 source tag.
- **Workbench-first explanations** - updates the public docs and landing copy
  around parent-led agents, durable documents, authenticated remote access,
  Docker/VPS operation, compact presentation, and the complete models, tools,
  memory, workflows, code, design, messaging, and voice surface.
- **Clearer public imagery** - leads the documentation with the Knowledge
  workspace, revision-tags screenshot assets, handles query strings in local
  image validation, and keeps architecture diagrams full width.
- **Public-site conversion contracts** - centralizes the marketing-page Google
  tag bootstrap and measures desktop download, Linux install-view, and
  installation-guide actions; this is public-website behavior, not Row-Bot
  application telemetry.
- **Progressive capability guide** - documents Auto and eager modes, tool and
  skill discovery, chat receipts, parent/child boundaries, troubleshooting,
  and the related Tools, Skills, extension, mobile, and request-lifecycle pages.
- **Remote-access guide** - documents trusted-address persistence and removal,
  exact-origin rules, assigned-interface warnings, externally managed settings,
  and the DNS, TLS, proxy, firewall, and reachability responsibilities Row-Bot
  deliberately does not assume.

### Tests And Release Validation

- **Capability-discovery coverage** - verifies ranking, collisions, manifests,
  schema validation, approvals, cancellation, execution budgets, child
  boundaries, persistence, transcripts, status, plugins, MCP, channels, mobile,
  and public documentation.
- **Context-management coverage** - verifies policy migration and resolution,
  complete-input accounting, compaction boundaries, summary validation,
  persistence, concurrency, failures, Agent and Chat Only parity, channels,
  SMS, mobile, and the desktop meter.
- **Remote-access coverage** - verifies route inventory, non-private interface
  classification, invitation revalidation, trusted-address mutation, runtime
  HTTP/WebSocket admission, managed-policy precedence, UI controls, and docs.
- **Provider and chat regressions** - verifies timeout phases, retry/no-replay,
  cancellation, provider-only credentials, catalog caching and qualification,
  first-class providers, Settings dialogs, and live/reopened trace styling.
- **Public-site contracts** - verifies fallbacks, internal links, versioned
  images, responsive calls to action, architecture lightboxes, generated pages,
  tag initialization, and download/install event payloads.

### Breaking Changes And Caveats

- Auto-select is the recommended external capability mode. Use **Settings →
  Tools → Capability loading → Load all external tools** when an older provider
  or integration requires every enabled external schema to be bound eagerly.
- Context policy version 2 interprets the historical local 32K and provider
  128K values as Auto because old settings did not distinguish defaults from
  explicit choices. Restore a deliberate provider 128K cap in Advanced context
  settings if required.
- Rolling compaction uses the selected model/provider to summarize older
  history. It does not create a new provider route, but cloud-selected tasks
  send the bounded aged range to that cloud provider as part of normal model
  use.
- Every trusted remote address admits the same single Row-Bot owner after
  invitation authentication. Add exact origins only when you control the route,
  and remove them when they are no longer needed.
- Direct HTTP remains unencrypted, and a non-private assigned interface may be
  externally routable. Prefer private Tailscale HTTPS or an operator-managed
  HTTPS reverse proxy outside a trusted LAN.
- Trusting an HTTPS origin does not create DNS, certificates, proxy trust,
  firewall rules, or a listener. Those remain explicit operator responsibilities.
- The public marketing pages load Google tag services and record the listed
  install/download interactions. The Row-Bot application itself adds no
  first-party telemetry or hidden phone-home behavior.
- The default OpenAI-compatible read-inactivity limit is now 900 seconds. Set a
  reviewed positive `ROW_BOT_OPENAI_COMPATIBLE_READ_TIMEOUT` value if an
  endpoint needs a different ceiling.

## v4.6.0 - Agent Orchestration, Remote Access & Docker Operations

This release builds on v4.5.0 with a durable-agent, document-processing,
multi-device, and server-operations pass. It turns delegated agents into one
recoverable parent-led orchestration, replaces synchronous document loading
with a bounded resumable queue and sharded index, gives one owner authenticated
access from desktop and remote browsers, ships an official hardened Docker/VPS
path, and aligns the chat, mobile, website, documentation, and release
validation surfaces around those capabilities.

### Automatic Agent Orchestration

- **One authoritative parent turn** - keeps the original agent responsible for
  planning, delegated work, follow-up waves, and the final response instead of
  turning child completions into disconnected summaries.
- **Required and background work** - distinguishes child results the parent
  must join from optional detached tasks that remain durable without blocking
  the foreground answer.
- **Dependencies and work waves** - supports ordered child dependencies,
  several rounds of delegation in one parent turn, duplicate-objective checks,
  and the existing per-parent and application-wide capacity limits.
- **Live child joins** - routes child completions, transient retries, approval
  requests, user steering, and stop events through an ordered durable inbox so
  the parent can react without polling or starting a replacement conversation.
- **Checkpoint-safe suspension** - records parent checkpoint identity, pending
  events, approvals, output metadata, and execution budget before a long-running
  parent releases its foreground stream.
- **Exactly-once completion** - uses durable leases and finalization claims to
  prevent duplicate parent runners, acknowledgements, synthesis, channel sends,
  or final chat answers when callbacks race.
- **Recovery and explicit resume** - repairs interrupted work after restart,
  restores already-recorded child terminal events, and revalidates the selected
  agents, model, workspaces, and Designer project before resuming.
- **Controlled retries and stops** - retries one classified transient child
  failure without breaking dependency barriers and supports individual or
  group stop while allowing the parent to close naturally.
- **Bounded context and execution** - orders and caps result packets, preserves
  worktree references, reuses the parent budget across event turns, and retains
  repeated-action termination and exactly-once budget finalization.

### Chat, Goals, Channels & Agent Activity

- **Compact inline Agent cards** - replaces bulky child-run output with compact
  live cards that show queued, running, approval, retry, stopped, failed, and
  completed states inside the conversation.
- **Parent Agent groups** - presents related child work as one durable group,
  streams lifecycle rows as children change, and keeps later delegation waves
  attached to the same parent generation.
- **Shared activity truth** - drives desktop, sidebar, mobile, Agent drawer,
  Buddy, and voice indicators from the same durable orchestration query rather
  than independent timers or optimistic UI state.
- **Transcript-safe restoration** - persists Agent metadata and ordering through
  checkpoints, reloads visible cards without duplicate completion rows, and
  places late child updates before future queued user turns.
- **Approval continuity** - surfaces child approvals in the parent transcript,
  deduplicates repeated approval notices, and resumes the original checkpoint
  after a decision.
- **Goal and workflow continuation** - lets Goal Mode continue after a completed
  orchestration and updates delegated Workflow steps to use the same durable
  parent/child lifecycle.
- **Channel-safe delivery** - carries orchestration acknowledgement, activity,
  approval, completion, and retry semantics through supported channel runtimes
  without sending preview drafts or duplicate final messages.
- **Cross-studio hardening** - protects concurrent Designer projects,
  Developer workspaces, filesystem confirmation, queued messages, tool traces,
  and stop handling while child agents are active.

### Durable Bounded Document Ingestion

- **Persistent batch queue** - replaces synchronous all-in-memory ingestion with
  SQLite-backed batches and jobs that survive restart and expose clear queued,
  indexing, searchable, extracting, completed, failed, cancelled, and duplicate
  states.
- **Bounded safe uploads** - streams files to staging while hashing, caps each
  file at 256 MiB, preserves a 2 GiB disk reserve, contains filenames, isolates
  interrupted cleanup, and allows same-name files when their contents differ.
- **Content deduplication** - skips duplicate bytes across existing documents or
  the same selected batch while retaining stable document IDs and source
  records.
- **Fair single-flight work** - uses a durable FIFO queue, leases, heartbeats,
  and one supervisor, and makes every document in a batch searchable before
  starting the slower extraction phase.
- **Pause, cancel, retry, and repair** - persists queue controls, resumes safe
  extraction checkpoints, restarts incomplete indexing, fails missing sources
  explicitly, and retires orphaned staging or work data.
- **Sharded atomic vectors** - builds embeddings in batches of at most 32 chunks,
  rolls index segments at 2,000 chunks, and publishes a new document manifest
  atomically so failed replacements leave the old searchable corpus intact.
- **Deterministic mixed search** - merges compatible new shards and legacy
  vectors into stable top-k results, excludes stale embedding configurations,
  and supports ID-specific removal, cache release, and bounded rebuilds.
- **Resumable knowledge extraction** - persists rolling map windows and
  hierarchical reductions in groups of at most eight, checks cancellation
  between provider calls, isolates failures by document, and commits document,
  graph, and Wiki Vault results idempotently.
- **Visible queue operations** - adds batch and job progress, pause/resume,
  cancel, retry, clear-finished, indexed-document management, status-bar
  activity, and queue/index health diagnostics to the Documents surface.

### Single-Owner Multi-Device Access

- **One owner, multiple presentations** - treats authenticated desktop, remote
  desktop, and compact/mobile sessions as the same Row-Bot owner; compact mode
  changes layout, not permissions.
- **Authenticated server mode** - adds `row-bot serve` for long-running headless
  operation and keeps server-mode loopback behind authentication instead of
  inheriting the desktop application's implicit local-owner trust.
- **Access management CLI** - adds `row-bot access invite`, listing, revocation,
  and redacted doctor commands without importing the UI runtime or printing a
  stored invitation secret more than once.
- **One-time invitations** - creates origin-bound, expiring invitation links,
  stores only hashes, permits exactly one concurrent claim, and returns terminal
  recovery pages for expired, cancelled, locked, or already-used links.
- **Durable revocable sessions** - adds instance-isolated HttpOnly cookies,
  authoritative server expiry, active renewal, logout, per-session revocation,
  whole-device revocation, pruning, and bounded secret-free audit records.
- **HTTP and WebSocket gate** - applies the same authenticated-owner and exact
  origin rules to normal requests and live connections, validates hosts and
  trusted proxies, and keeps webhook and launcher-control secrets separate.
- **Neutral public boundary** - exposes only minimal health/connect responses to
  unauthenticated callers and prevents invitation, cookie, credential, instance,
  and forwarded-origin details from leaking through errors or logs.
- **Remote Access settings** - adds route status, invitation creation, LAN bind
  controls, current-browser logout, connected devices, active sessions, and
  immediate revocation from both full and compact layouts.
- **Managed private HTTPS** - adds explicit Tailscale detection, reviewed plan
  and apply steps, owned-route conflict/rollback handling, restart-aware policy
  refresh, and precise cleanup of only Row-Bot-managed Serve routes.
- **Browser-local voice** - records in the authenticated browser, transcribes
  locally, and returns session-scoped local speech without starting the host
  microphone service or retaining browser media.
- **Transactional migration and recovery** - preserves legacy mobile owner
  sessions and the existing access database path, and includes the database
  family in backup, restore, and launcher recovery flows.

### Docker, VPS & Secret Persistence

- **Official server image** - adds a locked, multi-stage, non-root image with
  browser support, OCI version/revision labels, a persistent `/data` boundary,
  and a server health probe for amd64 and arm64.
- **Hardened Compose baseline** - publishes to loopback by default, runs with a
  read-only root filesystem, drops capabilities, enables
  `no-new-privileges`, bounds logs, uses tmpfs for ephemeral paths, and provides
  persistent data and secrets volumes.
- **Automatic credential persistence** - initializes an encryption key once in
  the isolated secrets volume and stores provider credentials as encrypted
  records so container replacement does not require re-entering account keys or
  fall back to plaintext.
- **Deployment variants** - adds release-image, source-build, VPS host-network,
  read-only secret-directory, host Caddy, and systemd examples with explicit
  public origins, trusted proxies, and multiple-instance isolation.
- **Complete operator runbook** - documents first invitation, health checks,
  private knowledge model setup, backup/restore, upgrade/rollback, remote voice,
  Tailscale, session recovery, deliberate removal, and credential preservation.
- **Container-aware Developer safety** - refuses nested Docker Sandbox execution
  inside the official container and never silently falls back from a requested
  missing sandbox to local host execution.
- **Owned-resource smoke tests** - adds a deterministic server smoke runner that
  uses a random loopback port, never pulls or builds, redacts secrets, and cleans
  only the exact labeled container and volume it created.
- **Release-only container publication** - verifies native amd64 and arm64
  images on relevant changes, checks release tag/commit identity, smokes images
  before registry login or push, then assembles GHCR multi-architecture version
  manifests and publishes `latest` only for final releases.
- **Reproducible docs publication** - pins the docs build environment,
  regenerates LLM exports before Docusaurus, and normalizes generated artifact
  line endings.

### Mobile, Website & Data Integrity

- **Private startup default restored** - resolves an unspecified bind host to
  direct loopback again while continuing to honor intentional LAN, proxy, and
  server configuration.
- **Safer pairing recovery** - records access-gate rejections and replaces a
  failed or spent pairing form with explicit recovery guidance so it cannot be
  submitted again.
- **Cleaner mobile conversations** - removes internal child-agent threads from
  Recent chats while preserving orchestration activity on the owning parent.
- **Narrow-screen composer fix** - contains the action row, truncates the model
  control, preserves the send button, and respects left, right, and bottom safe
  areas.
- **Evergreen marketing surface** - refreshes the public landing experience with
  progressive enhancement, device-aware desktop install choices, explicit
  mobile/server handoff, complete non-JavaScript fallbacks, and responsive
  navigation.
- **Canonical site navigation** - unifies landing, Features, Architecture,
  Contact, 404, and documentation navigation, metadata, footers, download
  destinations, sitemap entries, and shared assets while removing duplicate
  Docusaurus shadow pages.
- **Wiki Vault ID preservation** - quotes entity IDs in frontmatter and always
  parses `id` as text, preventing numeric-looking IDs from being coerced while
  remaining compatible with legacy unquoted files.

### Tests & Release Validation

- **Orchestration contracts** - covers schema repair, parent/child waves,
  dependencies, capacity, joins, ordered events, approvals, steering, retries,
  stopping, checkpoint identity, exactly-once delivery, and restart recovery.
- **Cross-surface regressions** - verifies Agent cards, transcripts, activity,
  Goals, Workflows, channels, Buddy, voice, Developer, Designer, mobile, and
  filesystem confirmation against the durable runtime.
- **Document durability tests** - covers upload bounds, hashing, deduplication,
  queue transitions, leases, cancellation, restart recovery, sharded publication,
  deterministic retrieval, resumable extraction, and once-only finalization.
- **Access security tests** - covers invitation races, cookie isolation, session
  renewal/revocation, HTTP/WebSocket parity, trusted proxy rules, single-owner
  authority, migrations, backups, Tailscale ownership, and redaction.
- **Container release contracts** - validates Dockerfile/Compose hardening,
  secret persistence, Developer container boundaries, smoke ownership, native
  architecture builds, release identity, and manifest publication order.
- **Documentation contracts** - verifies the Docker and remote-access runbooks,
  canonical marketing routes, mobile handoff, internal links, generated
  references, LLM exports, sitemap ownership, and Pages synchronization.

### Breaking Changes And Caveats

- Every authenticated remote browser is the full Row-Bot owner. Invitation
  links and active browser sessions therefore carry the same authority as the
  local desktop and should be created, shared, and revoked accordingly.
- `row-bot serve` does not grant implicit owner access merely because a request
  arrives from loopback. Create an invitation with `row-bot access invite` and
  authenticate the browser; direct desktop mode retains its local-owner path.
- Direct LAN mode uses unencrypted HTTP. Prefer Tailscale Serve or a correctly
  configured HTTPS reverse proxy outside a trusted private network, and set the
  exact public origin, allowed hosts, and trusted proxy CIDRs.
- Browser microphone capture requires a secure context. Remote voice therefore
  needs HTTPS except for browser-recognized local origins, and local voice model
  downloads remain explicit.
- Docker upgrades must preserve both the data volume and the secrets volume.
  Losing or changing the secrets-volume encryption key makes encrypted account
  credentials unreadable; backing up only `/data` is not a complete credential
  backup.
- Docker Sandbox mode is intentionally unavailable from inside the official
  Row-Bot container. Use an explicitly reviewed local mounted-workspace mode or
  run Developer Studio from the host when isolated Docker execution is needed.
- Document uploads are limited to 256 MiB each and require at least 2 GiB of
  staging free space. Cloud embedding or extraction providers receive document
  chunks only when the user has selected those providers.
- The GHCR image and multi-architecture version manifest become available when
  the GitHub release is published. `latest` is updated only for a non-prerelease
  release; release-pinned Compose deployments should use `4.6.0`.
- Published docs under `docs/assets`, `docs/docs`, `docs/img`, `docs/pagefind`,
  and `docs/search` remain generated artifacts. Update their source and run the
  documented synchronization flow instead of editing them directly.
- Windows signing, macOS notarization, clean-machine installer and container
  smoke tests, previous-version updater checks, and real provider/channel/MCP,
  remote-access, Tailscale, voice, and Computer Use validation remain manual
  release gates after CI artifacts are built.

### Files Changed

| File | Change |
|------|--------|
| `src/row_bot/agent_orchestrator.py`, `agent_runner.py`, `agent_runs.py` | Adds durable parent-led orchestration, ordered events, dependencies, retry, recovery, exactly-once finalization, and worktree-aware results. |
| `src/row_bot/tools/agent_tool.py`, `goals.py`, `tasks.py`, `threads.py` | Connects delegated tools, Goal/Workflow continuation, parent suspension, steering, and transcript-safe orchestration state. |
| `src/row_bot/ui/agent_drawer.py`, `streaming.py`, `transcript.py`, `sidebar.py` | Adds compact Agent groups/cards, live lifecycle rows, shared activity state, and durable transcript restoration. |
| `src/row_bot/document_jobs.py`, `document_uploads.py`, `document_index.py` | Adds bounded staging, durable queue control/recovery, atomic sharded vectors, deterministic retrieval, and health repair. |
| `src/row_bot/document_extraction.py`, `documents.py`, `ui/settings.py`, `ui/status_bar.py` | Adds resumable extraction, idempotent knowledge finalization, document queue operations, progress, and indexed-document management. |
| `src/row_bot/access/*`, `mobile/*`, `ui/access_context.py` | Adds the single-owner access model, invitations, sessions, cookies, middleware, route policy, diagnostics, migration, and compatibility boundary. |
| `src/row_bot/ui/remote_access_settings.py`, `access/tailscale.py`, `tunnel.py` | Adds owner-managed routes, devices/sessions, LAN controls, Tailscale Serve planning/apply/cleanup, and managed-tunnel gating. |
| `src/row_bot/voice/browser_client.py`, `voice/browser_local.py` | Adds secure browser capture, local transcription, and session-scoped browser speech output. |
| `src/row_bot/secret_store.py`, `providers/auth_store.py`, `channels/auth_store.py` | Adds encrypted persistent server credentials, read-only secret files, safe status, and conflict-aware provider/channel resolution. |
| `deploy/docker/*`, `deploy/reverse-proxy/*`, `deploy/systemd/*` | Adds the official image, hardened Compose variants, persistent secrets, Caddy, VPS, systemd, backup, upgrade, and operations examples. |
| `.github/workflows/container.yml`, `scripts/smoke_docker_server.py` | Adds native multi-architecture verification, release-only GHCR publication, manifest policy, and owned-resource container smoke coverage. |
| `src/row_bot/developer/*` | Makes sandbox execution container-aware and fails closed rather than silently substituting local execution. |
| `src/row_bot/ui/mobile.py`, `ui/mobile_chat.py`, `app_port.py`, `launcher.py` | Restores loopback defaults, filters child threads, fixes the compact composer, and supports authenticated headless launch. |
| `src/row_bot/wiki_vault.py` | Preserves numeric-looking entity IDs as text across export, search, and import. |
| `docs-site/docs/operations/*`, `deploy/docker/README.md`, `installer/README.md` | Documents remote access, Docker/VPS operation, credentials, backup/restore, upgrade, recovery, and container limitations. |
| `docs/site.css`, `docs/site.js`, `docs/features.html`, `docs/architecture.html`, `docs/contact.html` | Aligns the evergreen marketing and documentation navigation, mobile handoff, shared styling, metadata, and canonical routes. |
| `tests/subsystem/agents/*`, `tests/subsystem/knowledge_graph/*`, `tests/subsystem/access/*` | Adds deterministic orchestration, document-ingestion, and authenticated-access subsystem coverage. |
| `tests/integration/access/*`, `tests/contracts/installers/*`, `tests/docs/*` | Adds cross-route access security, Docker/release workflow, remote access, and public documentation contracts. |

---

## v4.5.0 - Secure Computer Use, Agent Budgets & Public Documentation

This release builds on v4.4.0 with a native-computer-control, agent-safety,
local-retrieval, and documentation pass. It adds an opt-in Computer Use beta
for native Windows and macOS applications, introduces checkpoint-safe work
budgets and configurable child-agent capacity, makes local embedding recall
recover cleanly when a cached model is unavailable or still loading, hardens
browser and live-control isolation, and publishes a comprehensive searchable
user guide with reviewed screenshots and machine-readable references.

### Native Computer Use (Beta)

- **Native application control** - adds a provider-neutral `computer_use` tool
  for launching allowlisted applications, selecting one target window, reading
  its accessibility tree or screenshot, clicking, typing, pressing keys,
  scrolling, and dragging in native desktop interfaces.
- **Browser remains separate** - keeps DOM-based browser automation as the
  preferred path for websites and routes native applications and operating
  system dialogs through the new Computer Use engine instead.
- **Task-scoped exclusive sessions** - gives one interactive local task an
  exclusive Computer Use lease covering discovery, capture, optional Vision
  fallback, and input, preventing overlapping agents from controlling the
  desktop at the same time.
- **Generation-bound targeting** - uses opaque target and element tokens that
  expire after observations, reconnects, approvals, target drift, and user
  takeover so stale coordinates or accessibility nodes cannot be replayed.
- **Live control card** - shows the active application, bounded ephemeral
  preview, current state, and direct Stop, Take over, and Resume controls in
  chat while shielding the preview during user or approval handoff.
- **Human takeover** - cancels queued mutations before handing control to the
  user, retains the paused lease, and requires a fresh target-window
  observation before automation can resume.
- **Point-of-risk approvals** - classifies routine and consequential desktop
  actions, always confirms foreground escalation and sensitive consequences,
  and hands credentials, OTPs, CAPTCHAs, biometrics, UAC/TCC, terminals,
  password managers, and secure desktops back to the user.
- **Vision fallback** - can send an ephemeral target-window screenshot to the
  configured Vision provider only when accessibility information is
  insufficient, with the active local or cloud disclosure shown in Settings.
- **Interactive-only boundary** - keeps Computer Use unavailable to schedules,
  channels, background workflows, child agents, headless/server callers, and
  plugin or general MCP exposure.

### Computer Use Setup, Privacy & Recovery

- **Off-by-default setup** - adds a state-driven Settings flow for enablement,
  installation, health checks, a Calculator verification run, repair,
  reinstall, removal, and an explicitly configured reviewed system binary.
- **Reviewed Cua runtime** - pins Cua Driver Rust 0.7.1 for Windows x86-64,
  Windows ARM64, and macOS universal, downloads it only after an explicit
  Install action, verifies the platform SHA-256, and extracts it into Row-Bot's
  private data directory without invoking the upstream installer or updater.
- **Mandatory telemetry disclosure** - requires Continue or Cancel before any
  Cua executable invocation and documents the reviewed upstream telemetry
  fields and endpoint; Row-Bot still adds no first-party telemetry.
- **Narrow driver allowlist** - exposes only the reviewed application,
  target-window observation, input, health, permission, configuration, and
  session operations while blocking recording, desktop-wide capture, CDP,
  arbitrary configuration, updates, autostart, telemetry mutation, skills,
  process control, and maintenance surfaces.
- **Ephemeral sensitive data** - excludes typed values from logs, history,
  checkpoints, approval payloads, memory, and durable media, and does not
  persist target-window screenshots.
- **macOS permission recovery** - detects missing Accessibility and Screen
  Recording access, explains the recovery steps, links directly to the
  relevant Privacy & Security panes, and rechecks readiness after permissions
  are granted or the app is re-added.
- **Runtime readiness diagnostics** - distinguishes disabled, disclosure,
  install, permission, test, ready, repair, and unsupported states with
  actionable, non-technical recovery guidance.

### Agent Runtime Budgets & Delegation

- **Checkpoint-safe work budgets** - gives every new logical agent turn an
  explicit model-iteration budget, charges one round per successful model
  response, persists progress through interrupts, and derives the LangGraph
  recursion ceiling from remaining capacity.
- **Graceful budget completion** - reserves an exactly-once, tool-free final
  response when the work-round budget is exhausted instead of surfacing a raw
  recursion error or leaving the run in an ambiguous state.
- **Repeated-action protection** - detects identical tool requests without
  storing their arguments, blocks the fourth repeat, and terminates continued
  no-progress loops on the fifth request.
- **Configurable runtime limits** - adds Settings controls for maximum work
  rounds, nested agent levels, active children per parent, active children
  across the app, and an optional child active-time limit.
- **Reviewed defaults** - starts new runs with 90 work rounds, one child level,
  three active children per parent, eight active children application-wide,
  and no child timeout.
- **Queued child capacity** - queues excess child agents in order until both
  parent and global capacity are available instead of rejecting them, while
  preserving Stop behavior for queued work.
- **Run snapshots and progress** - snapshots effective settings into durable
  Agent Run rows, records safe model-iteration counters and heartbeats, and
  keeps active runs on the limits they started with when Settings change.
- **Optional active-time timeout** - applies the configured child limit only
  while a child is executing, excludes queue time, and records a clear terminal
  timeout reason.

### Local Embeddings & Memory Recall Reliability

- **Working first-run default** - clearly discloses and selects the recommended
  private knowledge model download during first-run setup (about 700 MB), while
  preserving an opt-out and keeping ordinary recall cache-only.
- **Bounded model payload** - excludes unused GGUF, ONNX, and OpenVINO exports
  from local embedding downloads so the default setup fetches the runtime files
  Row-Bot uses instead of the full multi-format model repository.
- **Strict cache-only runtime** - resolves local embedding models from the
  existing Hugging Face cache and sets local-only loading so normal recall,
  indexing, status checks, and startup cannot trigger a surprise model
  download.
- **Explicit download and repair** - keeps network access behind the user-run
  local-model download or repair action and reports whether the selected model
  is cached, missing, loading, ready, or failed.
- **Shared background loading** - coalesces concurrent recall callers onto one
  local embedding load and gives the first recall a bounded grace period rather
  than starting duplicate model loads.
- **Fast deterministic fallback** - remembers missing, failed, or timed-out
  local-model state so later recall attempts fail fast and continue through
  bounded lexical and graph retrieval instead of stalling the response.
- **Visible fallback notice** - emits one safe per-generation notice explaining
  when semantic memory search fell back and points to the local model setup
  action without exposing memory content.
- **Recall diagnostics** - records semantic status, fallback code, wait time,
  retrieval-stage timings, selected counts, and bounded ranking details for
  troubleshooting.
- **Workflow-safe retrieval** - applies the same bounded fallback to agent
  turns and workflow knowledge lookups while preserving existing provenance,
  ranking, and no-mutation recall policy.

### Browser & Interactive Control Hardening

- **Thread and task isolation** - scopes browser tabs and live-control state to
  their owning thread/task and cleans them up when work finishes or a thread is
  removed.
- **Navigation policy** - validates browser destinations and redirects before
  mutation so unsafe or out-of-scope navigation cannot silently broaden an
  agent's authority.
- **Consequence-aware actions** - applies shared approval and consequence
  classification to browser mutations while keeping observation and control
  state explicit.
- **History redaction** - prevents sensitive typed values and unsafe action
  details from leaking into durable browser history or tool traces.
- **Cancellation and readiness** - makes browser operations responsive to Stop,
  reports unavailable runtimes clearly, and keeps takeover/resume state
  consistent with Computer Use.
- **MCP result isolation** - normalizes private Computer Use MCP results without
  registering its driver as a general MCP server or exposing unreviewed tools.

### Public Documentation & Website

- **Comprehensive user guide** - expands the Docusaurus site with concepts,
  request lifecycle, profiles/goals/agents, workflows, integrations, extension
  trust, operations, mobile/native guidance, knowledge provenance and repair,
  wiki vault, settings, and reference pages.
- **Control-level Settings reference** - generates a searchable inventory of
  visible Settings controls, defaults, declared ranges, dependencies, restart
  notes, security notes, and source locations.
- **Reviewed UI screenshot library** - refreshes desktop Settings and Home
  images and adds chat, approval, tool trace, profiles, workflows, Developer,
  Designer, Skills Hub, Plugin Marketplace, MCP, and mobile screenshots from an
  isolated neutral demonstration profile.
- **Safe capture automation** - refuses the normal Row-Bot data directory,
  disables background autostart and network status checks, seeds display-only
  provider/channel/plugin/MCP states, and validates screenshot review metadata.
- **Searchable static publication** - adds Pagefind search, committed GitHub
  Pages output under `docs/`, a generated sitemap, and structural validation of
  the published search artifacts.
- **Machine-readable docs** - publishes `llms.txt` and `llms-full.txt` alongside
  the human documentation and links them from the docs footer.
- **Docs CI coverage** - regenerates inventories and LLM files, checks generated
  references, validates screenshots and source, builds the review report and
  Docusaurus site, runs docs tests, and verifies the committed Pages artifact.
- **Publication synchronization** - adds a deterministic sync command that
  refreshes only generated documentation assets while preserving the
  hand-curated marketing homepage, feature pages, contact form, analytics, and
  shared site assets.
- **Navigation and mobile fixes** - restores reliable Home/Docs navigation,
  aligns the landing, feature, architecture, and contact pages, and improves
  responsive layouts without changing the desktop visual system.
- **Maintenance contract** - documents the authoritative UI coverage map,
  screenshot capture/review workflow, publication steps, and generated-file
  ownership, with repository attributes marking built docs as generated.

### Tests & Release Validation

- **Computer Use contracts** - adds deterministic fake-driver coverage for the
  private client, allowlist, leases, observation tokens, actions, approvals,
  cancellation, takeover, text privacy, Vision fallback, readiness, runtime
  manifest, installer package data, and UI state.
- **Agent budget coverage** - tests checkpoint schema, iteration charging,
  repeated-action termination, exactly-once finalization, settings validation,
  FIFO capacity queues, nesting limits, active-time timeout, and durable run
  progress.
- **Browser regressions** - adds focused cancellation, consequence, redaction,
  live-control, navigation, readiness, and tab-isolation tests.
- **Embedding regressions** - covers cache-only model resolution, shared loads,
  missing/failed/timeout fast paths, explicit repair downloads, fallback
  notices, recall timing, workflow knowledge lookup, and bounded ranking.
- **Documentation automation tests** - validates source coverage, screenshot
  metadata, generated references, Pagefind artifact structure, Pages sync, and
  cross-platform path handling.

### Breaking Changes And Caveats

- Computer Use is a beta, is off by default, and supports reviewed Windows and
  macOS artifacts only. Linux, unattended/background automation, channels,
  schedules, workflows, child agents, and headless callers are not supported.
- Enabling Computer Use requires accepting the separate Cua Driver telemetry
  disclosure. Cua telemetry is third-party behavior, not Row-Bot telemetry;
  canceling the disclosure leaves the tool disabled and does not install or run
  Cua.
- The Computer Use component is downloaded on demand and therefore needs
  network access for initial install or repair. Normal use runs the verified
  private local executable with its updater disabled.
- macOS users must grant Accessibility and Screen Recording access to the
  relevant Row-Bot/Cua application entries. Permission changes may require the
  app entry to be removed, re-added, and rechecked.
- Local embedding models are never downloaded implicitly during recall or
  ordinary startup. First-run setup clearly discloses and selects the
  recommended private knowledge model download by default, with an opt-out. If
  it is skipped or later damaged, use the explicit Settings action; recall
  continues with lexical/graph fallback in the meantime.
- Agent runtime limit changes apply only to new runs. A low work-round or child
  active-time limit can stop long tasks before they finish, while queued child
  time does not count toward the active-time limit.
- Published docs under `docs/assets`, `docs/docs`, `docs/img`, `docs/pagefind`,
  and `docs/search` are generated artifacts. Update their source and run the
  documented synchronization flow instead of editing them directly.
- Windows signing, macOS notarization, clean-machine artifact smoke tests,
  previous-version updater checks, and real provider/channel/MCP/Computer Use
  validation remain manual release gates after CI artifacts are built.

### Files Changed

| File | Change |
|------|--------|
| `src/row_bot/computer_use/*`, `src/row_bot/tools/computer_use_tool.py` | Adds the reviewed Cua client, runtime manifest/install/readiness flow, policy, exclusive service, and model-visible native application tool. |
| `src/row_bot/ui/computer_use.py`, `src/row_bot/ui/live_control.py` | Adds Computer Use Settings, telemetry disclosure, installation/repair, macOS permission recovery, ephemeral preview, and Stop/Take over/Resume UI. |
| `src/row_bot/tools/browser_tool.py`, `src/row_bot/ui/tool_trace.py`, `src/row_bot/ui/streaming.py` | Hardens browser and Computer Use routing, cancellation, navigation, redaction, live-control state, and tool traces. |
| `src/row_bot/agent_budget.py`, `src/row_bot/agent_settings.py`, `src/row_bot/agent.py` | Adds checkpointed model-iteration capacity, repeated-action detection, graceful terminal finalization, and typed local runtime settings. |
| `src/row_bot/agent_runner.py`, `src/row_bot/agent_runs.py`, `src/row_bot/tools/agent_tool.py` | Adds child-agent capacity queues, nesting and active-time limits, settings snapshots, budget progress, and durable terminal reasons. |
| `src/row_bot/ui/settings.py`, `src/row_bot/ui/agent_drawer.py`, `src/row_bot/tools/row_bot_status_tool.py` | Exposes agent runtime limits, Computer Use readiness, and safe live capacity/progress status. |
| `src/row_bot/embedding_providers.py`, `src/row_bot/embedding_config.py`, `src/row_bot/memory_policy.py` | Adds strict cache-only local embedding resolution, shared background loading, explicit download/repair, fallback notices, and diagnostics. |
| `src/row_bot/knowledge_graph.py`, `src/row_bot/documents.py`, `src/row_bot/tasks.py` | Applies bounded semantic fallback and timing to memory, document, and workflow retrieval paths. |
| `src/row_bot/mcp_client/requirements.py`, `runtime.py`, `results.py` | Adds private Cua runtime resolution and result handling without exposing the driver as a general MCP integration. |
| `docs/COMPUTER_USE_SECURITY.md`, `AGENTS.md`, `CONTRIBUTING.md` | Records the accepted Computer Use dependency/telemetry decision and tightens contributor rules for third-party telemetry review. |
| `docs-site/docs/*`, `docs-content/metadata/*`, `docs-site/static/img/screenshots/*` | Expands the public guide, generated references, coverage metadata, and reviewed real-UI screenshot set. |
| `scripts/docs/*`, `docs-content/MAINTENANCE.md`, `.github/workflows/docs.yml` | Adds safe docs capture/generation, review, validation, Pagefind build, GitHub Pages synchronization, and CI verification. |
| `docs/assets/*`, `docs/docs/*`, `docs/img/*`, `docs/pagefind/*`, `docs/search/*` | Publishes the generated Docusaurus, screenshot, search, sitemap, and machine-readable documentation artifacts. |
| `docs/index.html`, `docs/features.html`, `docs/architecture.html`, `docs/contact.html`, `docs/site.css`, `docs/site.js` | Overhauls the 4.4 marketing site, aligns navigation and shared styling, and improves responsive layouts. |
| `src/row_bot/version.py`, `scripts/cut_release.py`, `Start Row-Bot.command`, `installer/*`, `.github/workflows/release.yml` | Prepares the 4.5.0 runtime, CI, Windows, macOS, and Linux release surfaces and keeps the legacy macOS launcher fallback under the canonical release cutter. |
| `tests/contracts/*`, `tests/integration/computer_use/*`, `tests/subsystem/computer_use/*` | Adds deterministic Computer Use contracts, end-to-end fake-driver flows, safety invariants, installer coverage, and UI integration tests. |
| `tests/subsystem/agents/*`, `tests/subsystem/browser/*`, `tests/test_embedding_provider_config.py`, `tests/test_generation_stop.py` | Adds agent-budget, delegation, browser, local-embedding, fallback, and cancellation regression coverage. |

---

## v4.4.0 - Mobile Companion, Channel Streaming & Runtime Reliability

This release builds on v4.3.0 with a mobile-access, messaging, provider, and
runtime-reliability pass. It adds a secure browser-first mobile companion,
brings live agent streaming and interactive approvals to external channels,
surfaces child-agent approvals and completion notices in parent conversations,
makes Stop cancel stalled provider streams and subprocess-backed tools, restores
automatic model discovery with last-known-good catalog protection, hardens
Gemini tool-schema compatibility and Google Calendar concurrency, and expands
the recommended MCP catalog with Xquik.

### Mobile Web Companion

- **Phone-native shell** - adds a full-screen mobile interface with Chat,
  Activity, Workflows, Knowledge, and Settings navigation instead of shrinking
  the desktop drawers and studio chrome onto a phone display.
- **Mobile chat workflow** - adds conversation list/detail views, new-thread
  creation, attachments, skills, profile and model controls, generation status,
  and a persistent Stop control using the same durable threads as desktop.
- **Activity and approvals** - shows active chat generations, running workflows,
  recent workflow runs, tool approvals, and workflow approvals in one phone-safe
  surface with approve, deny, and stop actions.
- **Mobile workflow editor** - supports simple prompt workflows, schedules,
  profiles, model overrides, approval policy, persistent threads, channel
  delivery, enablement, and metadata while preserving advanced graph steps for
  desktop editing.
- **Mobile-safe settings** - adds stacked provider status and credential
  summaries, local skill enable/pin controls, and installed plugin enablement.
  Skills Hub and Plugin Marketplace installation/configuration remain desktop
  actions in Mobile V1.
- **Installable web app** - adds a PWA manifest, service worker, install
  metadata, and offline page while deliberately excluding authenticated and
  private Row-Bot surfaces from service-worker caching.
- **Mobile Access settings** - adds route discovery and phone pairing under
  Settings -> System for local-network access, optional Tailscale direct or
  Serve routes, an existing ngrok tunnel, and advanced custom origins.
- **QR pairing and device control** - creates short-lived single-use QR links,
  stores session tokens in HttpOnly cookies, lists paired phones and access
  events, and lets an authorized user revoke a phone immediately.
- **Remote access gate** - protects remote HTTP and WebSocket traffic while
  keeping direct loopback desktop access open, rejecting forwarded-header
  localhost bypasses, and redirecting unpaired remote clients to pairing.
- **Local-first auth storage** - stores hashed pairing and device secrets,
  device scopes, revocation state, failed-attempt lockouts, and display-safe
  audit events in a dedicated local SQLite database.

### Channel Streaming, Approvals & Delivery

- **Shared streaming engine** - adds deterministic token and tool-event
  delivery with coalesced edits, typing keepalives, bounded previews,
  rate-limit-aware retries, platform-safe splitting, preview cleanup, and final
  send fallback when an edit cannot be completed.
- **Discord streaming** - streams through edited messages, keeps typing active,
  splits long final answers, retries with a fresh final message when necessary,
  and presents interactive approval buttons.
- **Slack native streaming** - uses Slack's native stream APIs when available
  and appropriate, falls back to edited messages when they are not, and adds
  Block Kit approval actions plus bounded retry-after handling.
- **Telegram draft streaming** - uses native message drafts for supported
  private chats, falls back to edit streaming elsewhere, respects UTF-16 message
  limits, and adds inline approve/deny controls.
- **WhatsApp and SMS behavior** - adds WhatsApp edit streaming, typing, split
  finals, and approval resume. SMS intentionally remains final-text-only with
  safe chunking and explicit YES/NO approval handling.
- **Goal Mode and plugin channels** - routes normal turns, Goal Mode turns,
  interrupted/resumed turns, and plugin-owned channel turns through the shared
  delivery path without duplicate final responses.
- **Checkpoint repair** - persists delivered assistant answers when a channel
  checkpoint contains only the human turn, without duplicating an assistant
  message already written by the agent graph.
- **Durable terminal notices** - delivers compact, once-only child-agent and
  Goal Mode completion/failure notices, retains failed notices for retry, and
  reconciles them when configured channels start again.

### Child Agents, Approvals & Generation Control

- **Parent-thread approval surfacing** - appends durable, deduplicated child
  agent approval requests to the parent conversation so background work cannot
  wait invisibly.
- **Clear approval reasons** - prefers the model-supplied reason in approval
  cards, redacts and bounds display text, and retains the raw action payload for
  the actual safety decision.
- **Shell and Developer rationale** - adds an explicit approval-reason field to
  shell and Developer commands so requested command execution can explain why
  it is needed.
- **Child-agent lifecycle messages** - preserves direct and delegated run
  metadata, completion summaries, queued-turn ordering, checkpoint reloads, and
  once-only rendering across parent and child conversations.
- **Shared cancellation scope** - links an active generation to provider
  requests, subprocesses, tool waits, and its spawned child runs so Stop has one
  consistent cancellation path.
- **Stalled provider cancellation** - closes in-flight direct OpenAI,
  Anthropic, xAI, MiniMax, OpenRouter, OpenCode, subscription, and compatible
  transport responses so a blocked network stream no longer leaves a thread
  stuck in Thinking.
- **Tool and process cancellation** - extends Stop to shell commands, Developer
  processes, MCP probes and calls, browser operations, voice turns, and other
  subprocess-backed work, with a clear stopped result where appropriate.
- **Scoped child cancellation** - stops only child runs linked to the cancelled
  generation and wakes/detaches queued generation state without terminating
  unrelated agent work.

### Providers, Models & Tool Schemas

- **Automatic catalog discovery restored** - returns Codex and other registered
  providers to targeted and scheduled model refreshes, including discovery of
  newly available subscription models.
- **Last-known-good catalogs** - preserves provider-specific cached rows when a
  refresh is empty, fails, or loses a later pagination page, and replaces only
  rows for a provider whose refresh completed successfully.
- **Visible catalog provenance** - reports live, cached, and fallback outcomes
  in provider settings so a retained catalog is distinguishable from a fresh
  provider response.
- **Provider-scoped schema policy** - adds a compatibility inspector for tool
  input schemas without rewriting the tools used by unaffected transports.
- **Gemini array compatibility** - checks the effective Google adapter output
  for typed array `items`, filters optional incompatible tools while preserving
  order, and fails clearly when an explicitly requested tool is incompatible.
- **Built-in schema repairs** - gives Gmail recipient arrays and Goal
  evidence/blocker arrays concrete item types while continuing to normalize
  legacy scalar or structured inputs safely.
- **Provider matrix coverage** - expands deterministic and opt-in live-provider
  policy checks for catalog ownership, pagination, routing, current-model
  discovery, media capability, and tool-schema conversion.

### Google Calendar & MCP

- **Request-scoped Calendar clients** - creates an independent Google Calendar
  service for each operation so concurrent tool calls do not share an unsafe
  client instance.
- **Safe concurrent OAuth refresh** - makes Calendar token refresh single-flight
  and atomic when several operations discover an expired token together.
- **Serialized mutations and bulk create** - orders same-turn writes and adds a
  native multi-event create operation that preserves result order and reports
  partial failures clearly.
- **Retry and reconciliation** - retries transient SSL and backend failures with
  fresh services, returns structured permanent errors, and reconciles ambiguous
  timeouts so a backend-committed event is not created twice.
- **Typed Calendar operations** - preserves search, create, update, move, and
  delete while exposing typed attendee, conference, timezone, notification,
  calendar, and bulk-event inputs.
- **Xquik MCP catalog entry** - adds Xquik for X/Twitter data access through
  streamable HTTP with API-key header setup, capability metadata, and explicit
  high-risk approval guidance for its generic executor.
- **MCP configuration integrity** - preserves marketplace metadata when an
  installed server is edited, refreshes cached agent tools after MCP changes,
  normalizes interrupted probes, and avoids repeatedly restarting failed
  servers until an explicit refresh.
- **Generated reference refresh** - updates public generated references for the
  expanded channel, mobile, MCP, provider, approval, settings, storage, and tool
  inventories.

### UI Fixes, Tests & Release Validation

- **Active-thread spinner restored** - returns the sidebar generation spinner
  to the active thread and limits it to genuinely streaming state while
  preserving pinned-thread and recency ordering.
- **Mobile test coverage** - adds deterministic subsystem and integration tests
  for pairing, cookies, access gating, remote routes, PWA privacy, Tailscale,
  chat, workflows, settings, and mobile-shell routing.
- **Channel test coverage** - adds transport and shared-engine tests for edit
  cadence, native fallback, typing, rate limits, overflow, message splitting,
  approvals, checkpoint persistence, Goal Mode, terminal notifications, and
  plugin-channel delivery.
- **Cancellation test coverage** - adds focused tests for provider HTTP
  cancellation, subprocess termination, generation Stop, shell, browser, MCP,
  Developer, voice, and generation-linked child agents.
- **Provider and tool coverage** - adds model-catalog failure/pagination tests,
  Gemini schema contracts, Gmail and Goal schemas, Xquik configuration, and
  Google Calendar concurrency, retry, reconciliation, and bulk-create tests.
- **Run and approval regressions** - expands coverage for queued control
  messages, child-agent lifecycle cards, approval display safety, thread titles,
  tool filtering, and active-run rendering.

### Breaking Changes And Caveats

- Mobile is a companion to a running Row-Bot host, not a separate cloud-hosted
  service. The desktop host must remain running and reachable through the
  selected local network, Tailscale, ngrok, or custom route.
- Remote routes are pairing-gated, but exposing Row-Bot through a public tunnel
  still makes the pairing endpoint internet-reachable. Keep tunnel URLs and
  short-lived pairing links private, review access events, and revoke devices
  that are no longer trusted.
- Mobile V1 does not expose Developer Studio, Designer Studio, Skills Hub
  install/create flows, Plugin Marketplace install/configure/update flows, or
  every advanced workflow graph control. Those remain desktop-only.
- Channel streaming depends on platform capabilities and configuration. Slack
  and Telegram fall back to edit streaming when native streaming is unavailable;
  SMS remains final-text-only by design, and long messages may arrive in parts.
- Gemini now filters optional tools whose effective schemas contain untyped
  arrays. If an incompatible tool was explicitly selected, agent creation fails
  with a schema error instead of sending a request Gemini will reject.
- Xquik's generic executor remains classified high risk. Review its requested
  action and metered/private-data implications before approving it.
- Windows signing, macOS notarization, clean-machine artifact smoke tests,
  previous-version updater checks, and real provider/channel/MCP validation
  remain manual release gates after CI artifacts are built.

### Files Changed

| File | Change |
|------|--------|
| `src/row_bot/mobile/*`, `src/row_bot/ui/mobile*.py`, `src/row_bot/ui/head_html.py` | Adds mobile authentication/storage/routes, access gating, PWA metadata, phone-native chat/activity/workflow/settings surfaces, and mobile layout behavior. |
| `src/row_bot/app.py`, `src/row_bot/ui/settings.py`, `src/row_bot/ui/chat*.py`, `src/row_bot/ui/state.py` | Routes paired phones into the mobile shell, adds Mobile Access settings, and integrates shared mobile chat and generation controls. |
| `src/row_bot/channels/streaming.py`, `src/row_bot/channels/thread_notifications.py` | Adds the shared streaming engine and durable child-agent/Goal Mode channel notification delivery. |
| `src/row_bot/channels/discord_channel.py`, `slack.py`, `telegram.py`, `whatsapp.py`, `sms.py` | Adds platform-aware live delivery, approvals, splitting, fallback, checkpoint persistence, and final-text-only SMS behavior. |
| `src/row_bot/plugins/channel_runtime.py`, `src/row_bot/channels/runtime.py` | Integrates plugin-owned channels and Goal Mode with shared streaming, resume, and terminal-notification behavior. |
| `src/row_bot/agent_run_messages.py`, `approval_messages.py`, `agent_runner.py`, `agent_runs.py`, `tasks.py` | Adds durable parent/child lifecycle and approval messages, display-safe approval reasons, source auditing, and terminal notice state. |
| `src/row_bot/cancellation.py`, `process_cancellation.py`, `src/row_bot/providers/transports/*cancellable*.py` | Adds generation-scoped HTTP and subprocess cancellation and transport adapters for stalled direct-provider streams. |
| `src/row_bot/providers/runtime.py`, `src/row_bot/tools/shell_tool.py`, `browser_tool.py`, `src/row_bot/developer/runtime.py`, `src/row_bot/mcp_client/runtime.py` | Propagates Stop through providers, shell, browser, Developer, and MCP operations. |
| `src/row_bot/providers/model_catalog_cache.py`, `src/row_bot/models.py`, `src/row_bot/providers/codex.py`, `src/row_bot/ui/provider_settings.py` | Restores automatic model discovery, protects last-known-good provider rows, and surfaces live/cached/fallback catalog state. |
| `src/row_bot/providers/tool_schema.py`, `src/row_bot/agent.py`, `src/row_bot/tools/gmail_tool.py`, `goal_tool.py` | Adds provider-scoped schema inspection, Gemini compatibility filtering, and typed built-in array schemas. |
| `src/row_bot/tools/calendar_tool.py` | Adds request-scoped Calendar clients, safe OAuth refresh, serialized writes, bulk create, retries, reconciliation, and typed operation contracts. |
| `src/row_bot/mcp_client/recommended_servers.json`, `config.py`, `conflicts.py`, `runtime.py`, `src/row_bot/ui/mcp_settings.py` | Adds and hardens Xquik marketplace integration, metadata preservation, runtime cache invalidation, and interrupted-probe handling. |
| `src/row_bot/ui/sidebar.py`, `src/row_bot/threads.py`, `src/row_bot/ui/render.py`, `streaming.py` | Restores active-thread activity feedback and hardens titles, run rendering, approvals, and generated response persistence. |
| `README.md`, `docs/ARCHITECTURE.md`, `docs/RELEASING.md`, `docs/SOURCE_LAYOUT.md`, `installer/README.md` | Updates user-facing capabilities, mobile setup/security, architecture ownership, release workflow, packaging coverage, and 4.4.0 installer examples. |
| `docs-site/docs/*`, `scripts/docs/*` | Refreshes user-guide and generated reference content for approvals, channels, MCP, providers, settings, storage, and tools. |
| `src/row_bot/version.py`, `installer/row_bot_setup.iss`, `installer/install_deps.bat`, `installer/Row-Bot.app/Contents/Info.plist`, `.github/workflows/*` | Bumps 4.4.0 version sources, installer copy, workflow defaults, macOS bundle metadata, and the docs CI Python baseline. |
| `scripts/cut_release.py`, `.github/ISSUE_TEMPLATE/bug_report.yml`, `tests/test_brand_constants.py`, `tests/test_linux_support.py` | Extends release automation and contracts for installer copy, user-agent versions, recursive mobile payload coverage, and the 4.4.0 bug-report placeholder. |
| `tests/subsystem/mobile/*`, `tests/integration/mobile/*` | Adds deterministic mobile pairing, security, PWA, route, shell, chat, workflow, and settings coverage. |
| `tests/subsystem/channels/*`, `tests/subsystem/providers/*`, `tests/subsystem/tools/*`, `tests/test_*.py` | Adds focused channel streaming, approval, cancellation, provider catalog/schema, MCP, Calendar, thread, and run-state regression coverage. |

---

## v4.3.0 - Plugin System v2, Requesty, Prompt Cache & Release Hardening

This release builds on v4.2.0 with a broad extension, provider, workflow, and
release-readiness pass. It completes Plugin System v2, adds plugin-owned
channels and marketplace tooling, introduces Requesty as a first-class
provider, makes prompt context and Anthropic prompt-cache behavior explicit,
moves workflows to profile-first agent execution, adds Developer Studio
worktrees, replaces the macOS tray fallback with a native tray host, removes
the old Thoth rebrand migration from startup, and hardens CI, dependency, and
installer validation before the 4.3.0 release.

### Plugin System v2 & Marketplace

- **Manifest v2 contract** - defines `schema_version: 2` plugin manifests with
  supported extension surfaces for native tools, plugin-packaged MCP servers,
  bundled skills, and channels.
- **Declarative plugin metadata** - adds validation for plugin IDs, versions,
  minimum Row-Bot versions, permissions, settings, secrets, auth declarations,
  health checks, and supported `provides` entries.
- **Plugin API expansion** - extends `plugins.api` with public tool, channel,
  attachment, outbound callback, result, settings, secret, webhook, pairing,
  allowlist, and health-check helpers so plugins can integrate without
  importing Row-Bot internals.
- **Native Plugin Center** - expands the in-app plugin UI to render metadata,
  permissions, settings, secrets, auth status, health checks, tools, channels,
  bundled skills, logs, marketplace updates, enablement, reload, and uninstall
  controls from Row-Bot-owned UI.
- **Marketplace install/update flow** - adds cached marketplace indexes,
  checksum-aware local or remote installs, stale-cache fallback, installed
  version/update metadata, disabled-by-default installation, and immediate
  runtime refresh after plugin changes.
- **Plugin developer tools** - adds plugin linking, reload, doctor, validation,
  local marketplace index generation, devtool helpers, and examples for native
  tools, settings/secrets, MCP-backed tools, and fake channels.
- **Plugin templates** - adds native-tool, MCP-tool, and channel templates under
  `src/row_bot/plugins/templates/` for repeatable plugin authoring.
- **Plugin safety sandbox** - tightens loader validation around dangerous
  constructs, unsupported extension surfaces, UI framework imports, Row-Bot
  internal imports, old Thoth manifests, stale code, plugin dependencies, and
  runtime refresh behavior.
- **Plugin skill scoping** - keeps plugin-provided skills tied to plugin
  enablement and Agent Profile tool boundaries, so selected-tool profiles do
  not receive unrelated plugin instructions.
- **Plugin MCP bridge** - lets plugin-packaged MCP server declarations follow
  plugin enablement and appear or disappear with the owning plugin's runtime
  inventory.

### Plugin Channels, Messaging & Bot Auth

- **Public plugin channel runtime** - adds a core bridge that lets plugin-owned
  channels route inbound messages through Row-Bot's normal channel, agent,
  Goal Mode, approval, media, and generated-file delivery paths.
- **Plugin channel attachment handling** - reuses the shared channel media
  pipeline for plugin-channel audio transcription, image analysis, document
  extraction, inbox persistence, workspace copy, size limits, and generated
  image/video/file delivery.
- **Plugin webhooks** - adds namespaced plugin webhook registration under
  `/plugin-webhooks/{plugin_id}/{name}`, with webhook handlers disabled when
  the owning plugin is disabled, unloaded, uninstalled, or fails load.
- **Bot Framework auth helpers** - adds plugin-facing helpers for Bot Framework
  JWT validation, OpenID/JWKS discovery, issuer/audience checks, and
  display-safe failure reporting.
- **Channel registry integration** - teaches the channel registry and tool
  factory how to include plugin-owned channels while preserving native channel
  capability checks and generated send/photo/document tools.
- **Thread-scoped channel commands** - fixes Telegram model switching and
  related channel commands so model changes stay scoped to the active channel
  thread instead of leaking across conversations.
- **Channel output assembly** - centralizes channel answer/tool-report assembly
  so plugin and native channel responses have the same readable final shape.
- **Channel UI polish** - refreshes channel monitor and sidebar status surfaces
  so running native and plugin channels stay visible without crowding the
  conversation list.

### Providers, Prompt Context & Workflow Agents

- **Requesty provider** - adds Requesty as a first-class OpenAI-compatible
  provider with provider definition, setup/settings support, auth mapping,
  catalog URL handling, provider-qualified refs, and routing through the shared
  OpenAI-compatible transport.
- **Requesty catalog normalization** - maps Requesty's `context_window`,
  `supports_tool_calling`, `supports_reasoning`, `supports_vision`,
  modality, task, and metadata fields into Row-Bot capability snapshots.
- **Requesty surface filtering** - filters embedding, audio, image, video,
  moderation, realtime, and other non-chat Requesty rows out of Brain/agent
  surfaces while preserving vision and tool-capable chat models.
- **Provider credential dialogs** - moves provider credential collection into
  row-specific dialogs so Settings can avoid exposing or confusing unrelated
  provider secret fields.
- **Provider selection hardening** - improves provider resolution, catalog
  cache behavior, readiness checks, and Quick Choice compatibility for
  provider-qualified refs, Requesty, xAI OAuth, and existing providers.
- **Explicit prompt context contract** - splits prompt assembly into named
  stable and ephemeral sections so identity, profile, platform, self-knowledge,
  tools, skills, plugins, background overrides, memory recall, date/time,
  Developer, Designer, channel, and history context have deterministic cache
  behavior.
- **Anthropic prompt-cache markers** - applies Anthropic `cache_control`
  markers only to eligible stable system content for the direct Anthropic API,
  while keeping conversation history and ephemeral turn data unmarked.
- **Prompt cache metrics** - normalizes provider prompt-cache read/write token
  counts across common metadata shapes for diagnostics and status reporting.
- **Profile-first workflow agents** - migrates workflows toward Agent Profile
  execution, maps compatible legacy workflow policies to built-in or generated
  profiles, preserves review/blocked status when policy cannot be mapped, and
  surfaces migration notes in workflow editing.
- **Workflow profile defaults** - adds a default workflow Agent Profile path so
  new workflows start from explicit profile policy rather than implicit legacy
  skill/tool snapshots.

### Developer Studio, UI & Desktop Polish

- **Developer worktrees** - adds durable per-thread, child-agent, and workflow
  worktree allocation with owner records, branch naming, base branch/commit
  tracking, cleanup state, metadata, and failure preservation.
- **Worktree seeding** - can seed a Developer worktree from current staged,
  unstaged, and untracked changes or from the last commit, while requiring a
  real Git repository root and safe path handling.
- **Developer workspace UI refresh** - reorganizes Developer Studio around
  workspace identity, thread selection, profile/run controls, branch controls,
  inspector panels, responsive layout, and safer overflow behavior.
- **Recent workspace visibility** - fixes Developer Studio so all recent
  workspaces can be shown instead of being hidden by an overly narrow recent
  list.
- **Sidebar pinning and thread actions** - adds thread pinning, places the pin
  toggle before other row actions, and updates thread action helpers so pinned
  chat and Developer threads sort predictably.
- **Natural progress updates** - improves long-running interactive status text
  so agent runs can report progress in a more human, less repetitive way while
  preserving durable run state.
- **Monochrome sidebar cleanup** - refreshes sidebar iconography, status
  badges, action placement, and monitor styling for a cleaner desktop shell.
- **Streaming/render reliability** - hardens streaming reattach, grouped tool
  trace rendering, final content persistence, generated media handling, and
  disconnected-client timer behavior across chat, Developer, workflows, and
  channels.
- **Native macOS tray host** - adds a native Objective-C macOS tray helper and
  launcher integration so packaged macOS tray content stays visible and uses
  platform-native status item behavior.
- **Startup speed and legacy cleanup** - removes the old automatic
  Thoth-to-Row-Bot rebrand migration and post-migration notice from the hot
  startup path, keeping current startup focused on Row-Bot data only.

### Docs, CI, Packaging & Supply Chain

- **Public docs completion pass** - completes the user-guide pass across
  Docusaurus docs, generated reference pages, settings/home/chat/integration
  pages, real UI screenshot metadata, Pagefind integration, and docs validation.
- **Plugin documentation** - adds the Plugin System v2 technical reference,
  authoring workflow, validation commands, marketplace fixture layout, and
  plugin test guidance.
- **Prompt cache documentation** - adds the prompt context/cache contract with
  stable/ephemeral section inventory, provider gating rules, and verification
  expectations.
- **Installer verification plan** - adds the installer and CI verification plan
  covering local pre-push checks, PR gates, manual Installer Verify workflow,
  release artifact builds, and deferred clean-machine smoke coverage.
- **Test matrix source of truth** - adds `scripts/run_test_matrix.py` with fast,
  contracts, subsystem, coverage, deterministic, installer, app-smoke, PR, and
  release lanes aligned with repository ownership rules.
- **Dependency discipline** - moves dependency truth to `pyproject.toml` and
  `uv.lock`, adds locked `requirements.txt` export/check tooling, uses uv for
  Dependabot updates, and verifies runtime extras before release builds.
- **Supply-chain CI** - adds UV lockfile, OSV scanner, lint advisory/blocking,
  live e2e, and installer verification workflows, with vulnerable-package
  baselines tracked in `osv-scanner.toml`.
- **Release workflow hardening** - updates release CI to run the release matrix,
  verify version consistency, build/smoke Windows, Linux, and macOS artifacts,
  upload SHA256 manifests, and keep Windows signing local-only.
- **Installer payload coverage** - updates Windows, macOS, and Linux builders,
  installer docs, dependency setup, source payload comments, macOS tray
  bundling, Linux smoke paths, and packaged runtime dependency checks.
- **Agent instructions** - adds canonical `AGENTS.md`, a Claude companion file,
  updated contribution guidance, and clearer PR-template release/test prompts.

### Tests & Release Validation

- **Plugin coverage** - adds contract and subsystem tests for manifest v2,
  plugin API, registry/loader, state, installer, marketplace, UI contracts,
  devtools, webhooks, bot auth, plugin channels, plugin MCP tools, and plugin
  skill scoping.
- **Channel coverage** - adds channel contracts, registry tests, approval
  tests, plugin-channel runtime tests, channel model routing tests, and
  streaming/tool-output coverage.
- **Provider coverage** - adds Requesty tests plus broader provider catalog,
  runtime, selection, prompt-cache metric, prompt-cache payload, API-key dialog,
  readiness, and optional dependency coverage.
- **Workflow coverage** - adds profile-first workflow runtime, migration,
  approvals, graph, delegate-agent step, and profile override coverage.
- **Developer coverage** - adds Developer import gate, runtime command/process,
  sandbox, inspector snapshot, worktree manager, workspace thread, and UI
  contract coverage.
- **Installer/release coverage** - adds installer metadata, CLI smoke,
  release workflow contract, coverage summary, test matrix runner, dependency
  metadata, optional import, Linux support, and app port/startup coverage.
- **Migrated subsystem coverage** - adds contracts, fixtures, helper packages,
  source-test maps, legacy inventory, coverage inventory, deterministic
  subsystem lanes, and many focused tests while keeping retired monolith shim
  files out of new substantive coverage.
- **Regression coverage** - adds focused tests for memory graph regressions,
  condition operators, workflow audit fixes, thread pinning, tool config
  isolation, UI home contracts, sidebar grouping, and startup hardening.

### Breaking Changes And Caveats

- Plugin System v2 intentionally supports only native tools, plugin-packaged
  MCP servers, bundled skills, and channels. Plugins cannot add arbitrary app
  panels, custom NiceGUI, JavaScript, provider runtimes, memory providers,
  workflow triggers, general hooks, or custom settings tabs.
- Plugin manifests must use `schema_version: 2` and `provides.native_tools`;
  old Thoth plugin manifests or plugin code that imports Row-Bot internals are
  rejected or quarantined instead of loaded.
- Plugins install disabled by default. Users must review permissions, configure
  required settings/secrets, run health checks where relevant, and enable the
  plugin before it contributes tools, skills, MCP servers, or channels.
- Plugin channel adapters route through Row-Bot core for execution, approvals,
  media, Goal Mode, pairing, and webhook lifecycle. URL-only attachments are
  not fetched by core through the public plugin API.
- Requesty uses provider id `requesty` and provider-qualified refs such as
  `model:requesty:provider/model`. Its catalog is filtered so non-chat media,
  audio, embedding, moderation, and realtime rows do not appear as Brain/agent
  choices.
- Direct Anthropic is the only provider receiving Anthropic prompt-cache
  markers in this rollout. Anthropic-compatible providers such as MiniMax,
  OpenCode Anthropic Messages, and Claude Subscription do not receive
  `cache_control` markers until explicitly proven compatible.
- Current Row-Bot startup no longer runs the old automatic Thoth-to-Row-Bot
  rebrand migration. Users still on Thoth or very early Row-Bot builds should
  first install and launch a previous migration-capable Row-Bot release, then
  upgrade to 4.3.0.
- Windows signing remains local-only, and macOS notarization plus final
  clean-machine Windows/macOS/Linux smoke tests are still manual release gates
  after release artifacts are built.

### Files Changed

| File | Change |
|------|--------|
| `src/row_bot/plugins/manifest.py`, `api.py`, `loader.py`, `registry.py`, `state.py` | Implements Plugin System v2 manifest validation, public plugin API, loader sandboxing, runtime registration, enablement state, and reload behavior. |
| `src/row_bot/plugins/marketplace.py`, `installer.py`, `ui_marketplace.py`, `ui_plugin_dialog.py`, `ui_settings.py` | Adds marketplace caching/install/update flows and expands Plugin Center UI for settings, secrets, auth, health, logs, tools, skills, channels, and enablement. |
| `src/row_bot/plugins/channel_runtime.py`, `webhooks.py`, `bot_framework_auth.py`, `mcp.py`, `devtools.py` | Adds public plugin channel execution, namespaced plugin webhooks, Bot Framework auth validation, plugin MCP integration, and local plugin developer commands. |
| `src/row_bot/plugins/templates/*`, `examples/plugins/*`, `scripts/validate_plugin.py`, `scripts/build_plugin_index.py` | Adds plugin templates, example plugins, standalone plugin validation, and local marketplace index generation. |
| `src/row_bot/channels/*`, `src/row_bot/slash_commands.py`, `src/row_bot/tools/__init__.py` | Integrates plugin-owned channels, shared channel output assembly, generated channel tools, thread-scoped model commands, and channel runtime/tool registration updates. |
| `src/row_bot/providers/requesty.py`, `providers/catalog.py`, `providers/selection.py`, `providers/runtime.py`, `providers/readiness.py` | Adds Requesty provider support and hardens provider catalog normalization, model selection, runtime routing, and readiness behavior. |
| `src/row_bot/prompt_context.py`, `prompt_cache.py`, `agent.py`, `agent_context.py`, `models.py` | Adds explicit prompt section stability, direct-Anthropic cache marker gating, prompt-cache metrics, and model/provider context handling. |
| `src/row_bot/tasks.py`, `src/row_bot/ui/task_dialog.py`, `tests/subsystem/workflows/*` | Moves workflows toward profile-first agent execution with profile migration, defaults, review notes, and focused workflow coverage. |
| `src/row_bot/developer/worktrees.py`, `developer/ui.py`, `developer/runtime.py`, `developer/storage.py`, `developer/git.py` | Adds durable Developer worktrees, worktree seeding, recent workspace fixes, and refreshed Developer Studio UI/runtime behavior. |
| `src/row_bot/ui/sidebar.py`, `thread_actions.py`, `iconography.py`, `streaming.py`, `render.py`, `chat.py`, `command_center.py` | Adds thread pinning and UI polish while hardening streaming, transcript rendering, activity surfaces, and generated media handling. |
| `src/row_bot/launcher.py`, `installer/macos/RowBotTrayHost.m`, `installer/build_mac_app.sh`, `installer/build_mac_release.sh` | Adds native macOS tray hosting and launcher/build integration for visible packaged tray behavior. |
| `src/row_bot/migration/row_bot_legacy_rebrand.py`, `src/row_bot/ui/post_migration.py`, `tests/test_row_bot_legacy_rebrand.py`, `tests/test_post_migration_notice.py` | Removes the old automatic Thoth rebrand migration and post-migration notice from current startup. |
| `.github/workflows/*`, `scripts/run_test_matrix.py`, `scripts/export_locked_requirements.py`, `scripts/verify_runtime_dependencies.py`, `osv-scanner.toml` | Adds release/test matrix automation, lockfile/export checks, runtime dependency verification, OSV scanning, live e2e, installer verify, and release workflow hardening. |
| `pyproject.toml`, `uv.lock`, `requirements.txt`, `.github/dependabot.yml` | Moves dependency ownership to pyproject/uv lockfiles and keeps generated installer requirements in sync. |
| `installer/row_bot_setup.iss`, `installer/README.md`, `installer/build_installer.ps1`, `installer/build_linux_app.sh`, `installer/install_deps.bat` | Updates versioned installer metadata, payload validation, installer docs, Linux smoke paths, and Windows dependency setup. |
| `docs/PLUGIN_SYSTEM_V2.md`, `docs/PROMPT_CONTEXT_AND_CACHE.md`, `docs/INSTALLER_CI_VERIFICATION_PLAN.md`, `docs/RELEASING.md`, `docs/SOURCE_LAYOUT.md` | Adds plugin, prompt-cache, installer/CI verification, release, and source-layout documentation. |
| `docs-site/*`, `docs-content/*`, `scripts/docs/*` | Completes the public docs/user-guide pass, generated reference content, metadata, screenshots, search, and validation tooling. |
| `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`, `.github/PULL_REQUEST_TEMPLATE.md` | Adds and updates contributor/agent guidance, release-sensitive testing prompts, and project instructions. |
| `tests/contracts/*`, `tests/subsystem/*`, `tests/fixtures/*`, `tests/helpers/*`, `tests/integration/wiki_vault/*` | Adds deterministic contract, subsystem, fixture, inventory, source-test-map, wiki-vault, installer, provider, plugin, channel, workflow, Developer, MCP, memory, and regression coverage. |
| `tests/test_suite.py`, `tests/integration_tests.py`, `tests/test_memory_e2e.py` | Retires legacy monolith tests into compatibility shims while moved coverage lives in focused deterministic lanes. |

---

## v4.2.0 - Agent Profiles, Goal Mode, xAI Grok & Public Docs

This release builds on v4.1.0 with a larger orchestration and provider pass. It
introduces durable Agent Profiles, Goal Mode, child-agent delegation, first-class
xAI Grok OAuth support, Grok Imagine media generation, a new public docs site,
real UI documentation capture, and several provider/settings hardening fixes
that make model selection, OAuth status, and headless secret handling more
predictable.

### Agent Profiles, Goal Mode & Delegation

- **Agent Profiles runtime** - adds durable Agent Profiles with profile
  instructions, handoff contracts, usage guidance, tool policy, skill policy,
  context policy, workspace policy, approval policy, and enabled/disabled
  state.
- **Thread profile injection** - carries the active profile into normal agent
  runs and chat-only turns, including a structured profile prompt, policy
  summary, and warning path when a selected profile is missing or disabled.
- **Built-in profile library** - adds and refreshes built-in profiles for
  focused roles, including profile metadata, when-to-use guidance, tool
  constraints, and runtime snapshots used by child agents.
- **Profile commands and UI** - adds profile command handling, a Profile
  Library, profile picker, profile summaries, and profile-selection surfaces so
  users can choose or inspect an agent role without editing config files.
- **Goal Mode v1** - introduces durable per-thread goals with objective,
  status, progress, evidence, blockers, next step, turn count, active run id,
  and formatted status output.
- **Goal tool integration** - adds `goal_update` and `goal_status` tools so
  agents can report real progress, blockers, evidence, and completion state
  through the same durable Goal Mode record shown in the UI.
- **Child Agent runs** - adds durable child-agent runs with queued/running/
  terminal states, parent thread linkage, profile snapshots, context summaries,
  status messages, event logs, stop requests, and wait handling.
- **Agent delegation tools** - adds `delegate_work`, `agent_status`,
  `agent_wait`, `agent_stop`, `agent_profiles`, `agent_profile_save`,
  `agent_message`, and `agent_promote` for controlled multi-agent workflows.
- **Agent promotion paths** - lets completed child runs be promoted into a new
  Agent Profile or into a disabled manual workflow that can be reviewed before
  reuse.
- **Tool allowlists** - carries profile/tool allowlists into agent graph
  construction, plugin tools, and MCP tool injection so delegated work can be
  narrower than the parent thread's full tool surface.
- **Write-lock and queue safeguards** - adds active-run queue handling,
  single-writer protections, and approval coverage so child agents do not
  silently collide with parent work.
- **Activity and Goal UI** - adds Goal UI, Agent drawer, channel monitor
  surfaces, Command Center grouping, live profile/run status, and streaming
  updates for long-running delegated work.
- **Channel goal runtime** - extends channel command/runtime paths across
  Discord, Slack, SMS, Telegram, and WhatsApp so channel-driven work can carry
  goal and agent context consistently.

### xAI Grok OAuth Provider

- **xAI Grok first-class provider** - adds `xai_oauth` as a first-class,
  provider-qualified runtime for xAI Grok subscription access, separate from
  the existing xAI API-key provider.
- **OAuth PKCE support** - adds OAuth flow helpers, token storage, refresh
  handling, client-id status reporting, account/user/email hash metadata, and
  token health checks for the xAI Grok runtime.
- **xAI Responses transport** - adds a dedicated xAI OAuth Responses transport
  for chat/model runtime creation, prompt conversion, streaming behavior, and
  response normalization.
- **Model catalog integration** - wires xAI Grok into cloud model refresh,
  provider-qualified model refs, context-window lookup, model availability
  checks, cache entries, and status-only catalog reads.
- **Vision capability probing** - adds xAI OAuth vision probe support so
  vision-capable Grok models can be confirmed and reported instead of relying
  only on static assumptions.
- **Provider readiness and status** - adds runtime availability checks,
  provider status details, token-health timing, last runtime probe, last vision
  probe, model-count status, and OAuth client-id diagnostics.
- **Model picker integration** - adds xAI Grok provider labels, picker icons,
  inactive reasons, canonical provider refs, surface filtering, and short-lived
  provider-status caching for faster settings and picker rendering.
- **Setup and settings integration** - adds xAI Grok provider cards, connect
  state, setup-wizard copy, model settings rows, default handling, and
  provider-specific hardening in Settings.
- **Default/model-settings hardening** - fixes edge cases where xAI OAuth
  defaults, inactive provider state, or unsupported surfaces could leave model
  settings in a misleading state.

### Grok Imagine Media Generation

- **xAI OAuth media runtime** - adds Grok Imagine image and video generation
  through the OAuth-backed xAI Grok provider, including availability checks that
  use OAuth runtime status rather than API-key presence.
- **Curated Grok Imagine models** - adds `grok-imagine-image`,
  `grok-imagine-image-quality`, and `grok-imagine-video` options for xAI and
  xAI Grok media surfaces.
- **xAI media provider module** - adds a dedicated xAI media implementation for
  image, video, and image-to-video request construction and response handling.
- **Media picker filtering** - updates image and video model option builders so
  provider-qualified cache rows and OAuth-backed models appear only on
  compatible media surfaces.
- **Image/video tool integration** - updates image generation, video
  generation, and Row-Bot Status media reporting so xAI Grok media models are
  discoverable and diagnosable.
- **xAI API-key catalog improvements** - merges `/models` and
  `/language-models`, hides unusable rows, preserves curated chat extras, and
  exposes Grok Imagine media rows without leaking them into chat surfaces.
- **Image-to-video request fix** - fixes the xAI image-to-video request body so
  media generation requests match the provider's expected payload shape.

### Provider Secrets, Settings & Model Picker Reliability

- **Session-only secret fallback** - hardens provider secret handling when the
  OS keyring is unavailable, especially on WSL/headless Linux, by allowing
  newly entered secrets to work for the current process while keeping local
  metadata files secret-free.
- **Headless Linux guidance** - updates README and architecture docs to explain
  that persistent provider secrets need Secret Service, KWallet, or another
  secure Python keyring backend.
- **Custom endpoint auth errors** - improves custom OpenAI-compatible endpoint
  behavior when auth is required but no secret is available, returning a
  provider-specific message instead of silently falling through.
- **Provider settings feedback** - updates provider settings and setup wizard
  copy so unavailable keyring state, missing secrets, OAuth state, and provider
  readiness are surfaced more clearly.
- **Read-only picker path** - changes Quick Choice listing to avoid mutating
  provider config during ordinary picker reads, reducing settings churn and
  surprising writes.
- **Surface-aware inactive reasons** - annotates Quick Choices with clearer
  inactive reasons when a model is configured but unsupported on the requested
  chat, agent, vision, image, or video surface.
- **Provider status cache** - adds a short-lived picker cache for provider
  status checks so settings/model surfaces do not repeatedly refresh token
  health during one render pass.

### Public Docs, Website & Automation

- **4.1.0 landing page refresh** - updates the public landing page for the
  published v4.1.0 artifacts, refreshed provider positioning, social preview
  image, Linux install command, accessibility for video facades, and updated
  product demos.
- **Public docs site scaffold** - adds a Docusaurus-based docs site under
  `docs-site` with docs navigation, generated reference pages, custom styling,
  static architecture/contact pages, brand assets, favicon, CNAME, and package
  lockfile.
- **Docs content metadata** - adds structured metadata under `docs-content` for
  settings tabs, home tabs, dialogs, docs routes, UI surfaces, real UI
  surfaces, screenshots, how-to guides, and review status.
- **Real UI screenshots** - adds real app screenshot assets for app shell,
  chat, setup, home tabs, and settings tabs so docs show actual Row-Bot
  surfaces instead of placeholder illustrations.
- **Docs generation pipeline** - adds scripts for inventory collection, MDX
  generation, real UI docs generation, screenshot capture, demo data seeding,
  review report creation, `llms.txt` generation, schema helpers, and public
  docs validation.
- **Docs capture hooks** - adds app-side docs capture support so documentation
  scripts can drive and snapshot stable UI states.
- **Search and navigation** - adds Pagefind search integration, search page,
  generated reference index pages, settings docs, home docs, chat docs,
  integration docs, troubleshooting docs, and skill/plugin/MCP docs.
- **Docs CI workflow** - adds a GitHub Actions docs workflow and automated
  validation tests so generated docs, metadata, and screenshot references can
  be checked before publishing.

### UI, Status & Runtime Polish

- **Agent-aware Row-Bot Status** - expands Row-Bot Status output to include
  agent/profile/run and media-provider reporting used by diagnostics and
  delegated work.
- **Streaming and render updates** - updates streaming, render, transcript,
  tool-trace, and chat component paths so profile context, child-agent
  activity, tool traces, and long-running status updates remain visible.
- **Command Center polish** - reorganizes activity and goal status grouping so
  active goals, child agents, and related runtime events are easier to scan.
- **Home and setup capture stability** - adjusts Home, onboarding center, setup
  wizard, and settings surfaces used by both users and the real UI docs capture
  pipeline.
- **Tunnel and channel coverage** - updates tunnel behavior and channel runtime
  tests to cover the new agent/goal execution paths without weakening existing
  channel safety behavior.
- **Installer source-layout note** - refreshes the Windows installer source
  coverage comment to include the stability module in the packaged recursive
  source include.

### Tests & Release Validation

- **Agent and Goal coverage** - adds focused tests for active-run queues,
  approvals, agent commands, agent context, profiles, runtime profiles,
  runners, durable runs, tool allowlists, write locks, UI contracts, Goal Mode,
  channel goal runtime, and Row-Bot Status agent reporting.
- **xAI OAuth coverage** - adds provider and transport tests for OAuth token
  state, refresh behavior, provider status, model catalog integration,
  runtime availability, vision probing, model defaults, and setup/settings
  contracts.
- **xAI media coverage** - adds tests for xAI media model discovery, Grok
  Imagine image/video options, media tool routing, Row-Bot Status media output,
  and image-to-video payload behavior.
- **Provider secret coverage** - adds tests for auth-store fallback behavior,
  custom endpoint auth requirements, provider selection, provider catalog rows,
  and headless/no-keyring semantics.
- **Model picker and settings coverage** - expands model picker regression and
  settings-overhaul contract tests around provider-qualified refs, inactive
  choices, unsupported surfaces, and xAI OAuth defaults.
- **Public docs automation coverage** - adds docs automation tests for metadata
  inventory, generated pages, validation, screenshot references, and real UI
  docs generation inputs.
- **UI/runtime coverage** - expands tests for app-port stability, app
  hardening, chat tool trace UI, home performance, onboarding, skill
  activation, thinking retention, tunnel management, and status media paths.

### Breaking Changes And Caveats

- xAI Grok OAuth support is separate from the existing xAI API-key provider.
  API keys still use the `xai` provider path; subscription/OAuth-backed Grok
  runtime uses `xai_oauth` provider-qualified model refs.
- xAI Grok runtime and Grok Imagine media require a successful OAuth connection
  and upstream account/model access. If token health fails, related model rows
  may appear inactive until reconnect or refresh succeeds.
- Grok Imagine media models are intentionally scoped to image and video
  surfaces and should not appear as chat, agent, or vision-only models.
- Agent Profiles and Goal Mode create durable local run/goal records. Profile
  changes, promotions, and other destructive agent-management actions remain
  approval-gated.
- On systems without a secure keyring, newly entered provider secrets are
  session-only and must be re-entered after restart unless a secure keyring
  backend is configured.
- The landing-page changes in this commit range prepared the published v4.1.0
  site. Final v4.2.0 artifact links and the website landing-page refresh remain
  release-gate tasks after the release assets are live.

### Files Changed

| File | Change |
|------|--------|
| `src/row_bot/agent.py` | Carries Agent Profile context, tool allowlists, and profile snapshots through agent, chat-only, streaming, and resume paths. |
| `src/row_bot/agent_profiles.py`, `agent_context.py`, `agent_tool_catalog.py` | Adds Agent Profile storage, context assembly, built-in profiles, and tool catalog behavior. |
| `src/row_bot/agent_runner.py`, `agent_runs.py` | Adds durable child-agent spawning, run state, events, wait/stop handling, and parent linkage. |
| `src/row_bot/goals.py` | Adds durable Goal Mode state, progress formatting, evidence/blocker tracking, and current-goal helpers. |
| `src/row_bot/tools/agent_tool.py`, `goal_tool.py` | Adds delegation, run inspection, profile management, promotion, goal update, and goal status tools. |
| `src/row_bot/ui/agent_drawer.py`, `goal_ui.py`, `profile_library.py`, `profile_picker.py` | Adds Agent/Goal/Profile UI surfaces. |
| `src/row_bot/ui/command_center.py`, `streaming.py`, `render.py`, `chat.py`, `sidebar.py`, `tool_trace.py` | Updates activity, streaming, rendering, chat, sidebar, and tool-trace behavior for goals and agents. |
| `src/row_bot/channels/*`, `slash_commands.py`, `tasks.py`, `threads.py` | Updates channel runtime, slash commands, workflows, and thread metadata for goals and profiles. |
| `src/row_bot/providers/xai_oauth.py` | Adds xAI Grok OAuth provider runtime, tokens, catalog, probes, health checks, and status helpers. |
| `src/row_bot/providers/transports/xai_oauth_responses.py` | Adds xAI OAuth Responses chat transport. |
| `src/row_bot/providers/xai_catalog.py`, `xai_media.py` | Adds xAI catalog merging/curation and Grok Imagine media generation support. |
| `src/row_bot/providers/catalog.py`, `model_catalog.py`, `models.py`, `runtime.py`, `selection.py`, `media.py`, `status.py`, `readiness.py` | Wires xAI Grok OAuth, Grok Imagine media, provider-qualified refs, capability classification, readiness, status, and picker behavior into shared provider paths. |
| `src/row_bot/providers/auth_store.py`, `custom.py` | Hardens secret storage fallback and custom endpoint auth-required behavior. |
| `src/row_bot/ui/provider_settings.py`, `settings.py`, `setup_wizard.py`, `chat_components.py` | Updates provider setup/settings/model picker surfaces for xAI Grok OAuth, keyring fallback, and model-setting hardening. |
| `src/row_bot/tools/image_gen_tool.py`, `video_gen_tool.py`, `row_bot_status_tool.py` | Adds xAI Grok media routing and richer status diagnostics. |
| `src/row_bot/docs_capture.py` | Adds app-side support for real UI documentation capture. |
| `docs-site/*`, `docs-content/*`, `scripts/docs/*` | Adds the public docs site, generated docs metadata, real UI screenshot automation, validation, search, and review tooling. |
| `docs/index.html`, `docs/row_bot_preview.png` | Refreshes the public landing page and social preview image for the v4.1.0 site update. |
| `README.md`, `docs/ARCHITECTURE.md`, `installer/row_bot_setup.iss` | Updates keyring/headless guidance, architecture wording, and installer source-layout notes. |
| `tool_guides/agents_guide/SKILL.md`, `goal_guide/SKILL.md`, `row_bot_status_guide/SKILL.md` | Adds and updates tool guidance for agents, goals, and status diagnostics. |
| `tests/*`, `tests/docs/*` | Adds and expands agent, goal, xAI OAuth, xAI media, provider secret, model picker, settings, docs automation, channel runtime, status, and UI regression coverage. |

---

## v4.1.0 - Providers, Controlled Self-Evolution, Skills & Diagnostics

This release builds on v4.0.1 with a broad provider and runtime reliability
pass. It adds first-class Atlas Cloud support, introduces a Claude Subscription
provider path, lands controlled self-evolution, improves skill activation and
pinning, hardens custom tool creation, and fixes several model-picker,
streaming, voice, vision, setup, and diagnostics regressions that surfaced
after the 4.0.0 rebrand.

### Provider Runtime & Model Catalog

- **Atlas Cloud first-class provider** - adds Atlas Cloud as a native provider
  instead of treating it as a generic custom endpoint, with provider identity,
  setup copy, authentication wiring, runtime routing, and model references that
  behave like the existing first-class providers.
- **Atlas Cloud model catalog fetching** - adds live Atlas model discovery,
  cache integration, provider-qualified model refs, catalog refresh handling,
  and status/readiness checks so Atlas models appear through the same catalog
  path as other providers.
- **Atlas Cloud agent capability classification** - maps Atlas-hosted models
  into chat and agent-ready surfaces using the provider's API metadata plus
  curated fallbacks for known frontier/provider families, including OpenAI,
  Anthropic, Gemini, Qwen, Kimi, GLM, MiniMax, DeepSeek, and similar
  tool-capable chat models.
- **Atlas Cloud vision capability support** - classifies Atlas-hosted
  multimodal chat models as vision-capable where supported, including hosted
  OpenAI, Gemini, Anthropic, Qwen-VL, Kimi-VL, GLM vision, and related model
  families.
- **Atlas Cloud media-model filtering** - keeps Atlas image-generation and
  video-generation models out of chat, agent, and vision picker surfaces for
  this phase, preventing non-chat media models from leaking into incompatible
  workflows.
- **Atlas Cloud streaming fixes** - scopes the OpenAI-compatible buffered
  tool-call path so Atlas can stream assistant text after tool calls without
  disturbing existing OpenAI-compatible providers.
- **Atlas Claude transport handling** - adds Atlas-specific Claude behavior for
  streaming, tool-call replay, and native tool-history cleanup so
  Anthropic-hosted models behind Atlas can complete agent turns reliably.
- **OpenAI-compatible transport regression coverage** - expands tests around
  streaming, buffered tool output, Claude-shaped tool calls, and
  provider-specific transport behavior to protect OpenRouter and other existing
  compatible endpoints.
- **Provider capability resolution** - strengthens the shared
  capability-resolution path used by catalogs, readiness checks, vision
  routing, and agent eligibility so provider metadata, curated known-good
  families, and cached model data agree more consistently.
- **Provider status and readiness improvements** - updates provider readiness,
  runtime selection, status reporting, catalog cache behavior, and auth-store
  integration to support the new providers without changing the behavior of
  existing ones.

### Claude Subscription Provider

- **Claude Subscription provider support** - adds a first-class provider path
  for Claude Subscription usage, with provider registration, auth-state
  detection, model references, runtime selection, and setup/status surfaces.
- **Claude Subscription messages transport** - adds a dedicated transport for
  Claude Subscription message exchange, including prompt conversion, tool-call
  handling, and response normalization.
- **Claude Subscription auth and diagnostics** - adds provider
  subscription-auth helpers, external credential handling, readiness checks,
  and tests so the app can report whether the subscription runtime is actually
  available.
- **Provider selection integration** - wires Claude Subscription into
  provider/model selection without taking over Anthropic API-key behavior or
  other Claude-compatible provider paths.

### Controlled Self-Evolution

- **Controlled self-evolution engine** - introduces the first controlled
  self-evolution runtime, with structured change proposals, reviewable
  execution boundaries, persistence, and test coverage.
- **Self-reflection skill updates** - adds bundled self-reflection guidance so
  Row-Bot can reason about improvement opportunities through a constrained
  skill flow instead of ad-hoc code changes.
- **Dream-cycle integration** - connects controlled improvement work into the
  existing dream-cycle and memory-policy systems so reflection output can be
  captured and revisited safely.
- **Prompt and agent integration** - updates agent and prompt wiring so
  self-improvement behavior is explicit, bounded, and aligned with the rest of
  the assistant runtime.
- **Command Center visibility** - adds UI/status hooks for evolution state and
  related activity so controlled self-evolution is observable instead of hidden
  background behavior.

### Skills, Developer Tools & Custom Tool Builder

- **Skill pinning defaults** - adds default pinning behavior and activation
  tests so important skills can remain discoverable and stable across sessions.
- **Skill activation reliability** - improves the skill activation path and
  channel command handling, with coverage for pinned skills, command routing,
  and activation edge cases.
- **Custom tool builder hardening** - strengthens Git and virtualenv handling
  in the custom tool builder so new tool projects are created more reliably
  across local environments.
- **Developer Studio storage and capsules** - improves developer storage, tool
  capsule handling, and Developer Studio UI behavior used by the custom tool
  flow.
- **Tool-builder guidance updates** - refreshes the custom tool builder guide
  to reflect the safer Git/venv workflow and the current implementation.

### Chat, Voice & Model Picker Reliability

- **Anthropic thinking-block normalization** - fixes normalization of
  Anthropic thinking blocks so reasoning content does not corrupt downstream
  transcript handling.
- **Local voice talk submission fix** - repairs local voice talk submission so
  voice input can be sent through the normal chat path again.
- **Ollama vision cache handling** - fixes Ollama vision model detection to
  respect cached capability data instead of losing vision support after catalog
  refreshes.
- **Migration wizard repair** - fixes migration wizard UI and Ollama status
  behavior so setup and upgrade flows do not report misleading provider state.
- **Model-picker regression coverage** - adds tests around chat-only, vision,
  provider readiness, and model-picker behavior to prevent capability labels
  from drifting again.
- **Streaming batcher coverage** - expands streaming tests around batched output
  so incremental rendering remains responsive after provider and tool-call
  changes.
- **Chat keybinding coverage** - adds chat keybinding tests to protect composer
  behavior while provider and streaming internals continue to evolve.

### Insights, Status & Diagnostics

- **Insights status tray diagnostics** - fixes the insights status tray
  diagnostic path so provider and runtime issues are surfaced with more useful
  state.
- **macOS tray reliability** - restores the packaged macOS launcher to the
  pystray green/grey status dots after the native menu-bar icon path proved
  unreliable on test installs.
- **Row-Bot status tool updates** - refreshes the Row-Bot status tool and
  guide, including provider/media reporting paths used during diagnostics.
- **Provider settings and status UI** - updates provider settings, status
  checks, status bar, setup wizard, and related UI state for the new
  provider/runtime readiness model.
- **Home and performance stability** - improves home-screen performance
  behavior and adds UI performance coverage for the post-rebrand shell.
- **Application stability tests** - adds broader app-stability hardening tests
  around setup, settings, provider state, streaming, and catalog interactions.

### Documentation, Website & Architecture

- **Architecture docs refresh** - updates the architecture documentation and
  diagrams to match the Row-Bot rebrand and current runtime/provider structure.
- **Website download links** - updates the docs site download links for the
  v4.0.1 package line.
- **Runtime and provider documentation alignment** - updates README and docs
  surfaces touched by provider setup, installer guidance, and architecture
  diagrams.

### Tests & Release Validation

- **Atlas Cloud coverage** - adds first-class Atlas tests for model catalog
  fetching, capability classification, auth/setup behavior, OpenAI-compatible
  transport behavior, streaming, tool calls, and vision refs.
- **Claude Subscription coverage** - adds Claude Subscription auth, transport,
  provider runtime, and subscription-readiness tests.
- **Controlled self-evolution coverage** - adds controlled self-evolution tests
  around proposal handling, persistence, guardrails, and integration points.
- **Skill and command coverage** - adds tests for skill pinning, skill
  activation, channel skill commands, and custom tool builder flows.
- **Provider runtime coverage** - expands provider catalog, runtime, selection,
  readiness, auth-store, API-key storage, and subscription-auth tests.
- **UI and workflow coverage** - expands tests for migration wizard behavior,
  insights provider status, status media, chat keybindings, streaming batching,
  home performance, and settings/provider contracts.

### Breaking Changes And Caveats

- Atlas Cloud requires an Atlas Cloud API key and a successful catalog refresh
  before its live model list can be used.
- Atlas Cloud image-generation and video-generation models are intentionally
  hidden from chat, agent, and vision surfaces in this phase.
- Atlas capability labels depend on provider metadata plus curated known-good
  model families; newly released Atlas models may need a catalog refresh or
  future classification update before they appear with the most specific
  capability label.
- Claude Subscription support depends on the local subscription auth/runtime
  path being available and should not be confused with the Anthropic API-key
  provider.
- Controlled self-evolution is deliberately constrained to reviewable, bounded
  flows; it is not an unrestricted autonomous code modification mode.
- Custom tool builder reliability still depends on a working local Git and
  Python virtualenv environment.

### Files Changed

| File | Change |
|------|--------|
| `src/row_bot/providers/atlascloud.py` | Adds Atlas Cloud provider definition, setup metadata, catalog fetching, model filtering, and capability classification. |
| `src/row_bot/providers/claude_subscription.py` | Adds Claude Subscription as a first-class provider. |
| `src/row_bot/providers/transports/openai_compatible.py` | Updates OpenAI-compatible streaming/tool-call handling, including Atlas-scoped buffering behavior. |
| `src/row_bot/providers/transports/claude_subscription_messages.py` | Adds Claude Subscription message transport. |
| `src/row_bot/providers/capability_resolution.py` | Adds shared provider capability resolution for chat, agent, and vision readiness. |
| `src/row_bot/providers/catalog.py`, `model_catalog.py`, `model_catalog_cache.py` | Updates provider catalog discovery, caching, and model metadata handling. |
| `src/row_bot/providers/runtime.py`, `readiness.py`, `selection.py`, `status.py` | Updates runtime selection, provider readiness, selection, and status reporting for new provider behavior. |
| `src/row_bot/api_keys.py`, `external_credentials.py`, `providers/auth_store.py` | Updates provider authentication and credential-state handling. |
| `src/row_bot/models.py`, `vision.py` | Updates model refs and vision capability handling. |
| `src/row_bot/evolution.py` | Adds controlled self-evolution engine. |
| `src/row_bot/dream_cycle.py`, `memory_policy.py`, `prompts.py`, `agent.py` | Integrates controlled self-evolution, reflection, and provider/runtime behavior into agent flows. |
| `bundled_skills/self_reflection/SKILL.md` | Adds self-reflection guidance for controlled improvement work. |
| `src/row_bot/skills.py`, `skills_activation.py` | Adds skill pinning defaults and activation improvements. |
| `src/row_bot/developer/storage.py`, `developer/tool_capsules.py`, `developer/ui.py` | Hardens Developer Studio storage, tool capsules, and UI flows. |
| `src/row_bot/tools/custom_tool_builder_tool.py`, `tool_guides/custom_tool_builder_guide/SKILL.md` | Hardens custom tool builder Git/venv flow and updates guidance. |
| `src/row_bot/tools/row_bot_status_tool.py`, `tool_guides/row_bot_status_guide/SKILL.md` | Updates status diagnostics and guide behavior. |
| `src/row_bot/ui/*` | Updates provider settings, setup wizard, status surfaces, streaming, chat, home, sidebar, task dialog, and performance behavior. |
| `src/row_bot/channels/*` | Updates channel skill-command behavior across Discord, Slack, SMS, Telegram, and WhatsApp. |
| `docs/ARCHITECTURE.md`, `docs/index.html`, `README.md`, `installer/README.md` | Refreshes docs, download links, architecture diagrams, and installer guidance. |
| `tests/*` | Adds or expands Atlas Cloud, Claude Subscription, provider runtime, controlled self-evolution, skill pinning, custom tool builder, status, streaming, model picker, migration wizard, and UI performance coverage. |

---

## v4.0.1 - Ollama Model Picker Hotfix

This patch fixes a Settings -> Models regression in v4.0.0 where local Ollama
model selections could fail when Row-Bot saved a provider-qualified family ref
such as `model:ollama:llama3` but the Ollama daemon exposed the installed model
as a tagged runtime name such as `llama3:latest`.

- **Ollama model switching** - local Ollama family aliases now resolve to the
  installed daemon tag when there is one unambiguous match, while explicit tags
  and ambiguous families remain unchanged.
- **Provider runtime coverage** - the same alias resolution now applies through
  both the legacy model helpers and the provider runtime constructor used by
  chat-only/provider-backed local model paths.
- **Regression tests** - added focused coverage for unique and ambiguous Ollama
  family aliases, context lookup, provider-qualified picker values, and provider
  runtime construction.

Fixes #178. Thanks to @lihouwenbin for the original PR and investigation.

---

## v4.0.0 - Row-Bot Rebrand, Skills Hub, Voice, Providers & Installer Reliability

This is the public Row-Bot rebrand release. It moves the app from Thoth to
Row-Bot across product identity, repository metadata, installers, runtime paths,
release artifacts, documentation, launcher behavior, updater contracts, and
user-data locations. Existing 3.x data is preserved through a copy-first
migration path, so users can upgrade without losing rollback access to their old
Thoth data. Beyond the rebrand, v4.0.0 ships major upgrades to Smart Skills,
Skills Hub, realtime voice, provider discovery, approval modes, thread
organization, packaging, startup reliability, and release validation.

### Row-Bot Rebrand

- **Product identity** - app copy, bundled skills, tool guides, docs, release
  workflows, installer scripts, updater metadata, icons, and public repository
  links now use Row-Bot naming.
- **Repository rename support** - canonical public repository references now
  target `github.com/siddsachar/row-bot`.
- **Website contract** - public site configuration now supports `row-bot.ai`
  and the Row-Bot repository identity.
- **Brand assets** - adds Row-Bot glyphs, favicon, installer icon, docs imagery,
  runtime brand helpers, and brand-constant tests.
- **Release asset names** - v4 artifacts use `Row-Bot-X.Y.Z-Windows-x64.exe`,
  `Row-Bot-X.Y.Z-macOS-{arm64|x86_64}.dmg`, and
  `Row-Bot-X.Y.Z-Linux-ARCH.tar.gz`.
- **Linux command rename** - Linux installs expose `row-bot` as the user command
  and use the Row-Bot XDG data tree.
- **macOS app rename** - macOS packaging now builds `Row-Bot.app` instead of the
  legacy Thoth app bundle.
- **Windows launcher rename** - Windows launcher scripts, installer scripts, and
  shortcut entry points now use Row-Bot names.
- **Documentation refresh** - README, release docs, architecture docs, installer
  docs, issue templates, contributing docs, and release workflows now reflect
  the Row-Bot identity.

### Migration From Thoth 3.x

- **Copy-first migration** - Row-Bot reads legacy Thoth data, copies it into the
  new Row-Bot locations, and leaves the old data intact for rollback or manual
  recovery.
- **One-shot migration guard** - migration records completion state so normal
  launches do not repeatedly repair already-migrated data.
- **Legacy data coverage** - provider settings, channels, skills, MCP servers,
  plugins, Buddy assets, Designer workspaces, conversations, memories, tasks,
  media, updater state, and runtime config are covered by migration logic.
- **Plugin manifest repair** - legacy plugin manifests are repaired during
  migration so old minimum-version metadata does not block migrated plugins.
- **Post-migration notice** - adds UI and tests for showing users that migration
  completed and where their legacy data remains.
- **Compatibility fixtures** - migration tests cover copied data, guarded
  reruns, plugin metadata repair, runtime data paths, and Row-Bot brand/runtime
  assets.
- **Manual recovery path** - interrupted migrations can be retried after backing
  up both old and new data directories.

### Source Layout & Runtime Packaging

- **Package source layout** - runtime code now lives under `src/row_bot`, with
  compatibility cleanup for the old root-level layout.
- **Version module relocation** - version metadata now lives under the Row-Bot
  package and release scripts read it from the source-layout path.
- **Payload manifest** - adds app payload manifest generation and packaging
  compatibility checks.
- **Source layout docs** - adds `docs/SOURCE_LAYOUT.md` to document the package
  layout and compatibility expectations.
- **Smoke script updates** - app smoke and release helper scripts now understand
  the source-layout package.
- **Import compatibility coverage** - tests cover runtime imports, package
  metadata, installer payloads, and compatibility shims.

### Provider Runtime & Model Discovery

- **OpenCode providers** - adds first-class OpenCode provider support with
  runtime, selection, auth, catalog, and regression coverage.
- **MiniMax live discovery** - MiniMax models are discovered from the provider
  API instead of requiring hard-coded updates for every new model.
- **MiniMax capability mapping** - discovered MiniMax models are mapped into the
  model catalog with provider capabilities where available.
- **MiniMax stale cleanup** - stale MiniMax models can be removed automatically
  when they are no longer returned by the provider API.
- **Custom endpoint cleanup** - stale custom endpoint model references are
  cleaned up so old provider selections do not linger incorrectly.
- **Custom reasoning fixes** - custom OpenAI-compatible endpoints handle
  reasoning fields more reliably.
- **Custom vision fixes** - custom endpoint vision references and capability
  handling are repaired.
- **OpenAI-compatible transport coverage** - tests expand coverage around custom
  endpoint request shaping, provider refs, model catalog behavior, and
  live-provider discovery.
- **Provider settings updates** - provider UI and runtime settings now better
  reflect Row-Bot naming and newer provider catalog behavior.

### Chat, Attachments & Channels

- **Chat attachment bridge** - fixes the filesystem bridge used by chat
  attachments so local file references survive the intended handoff path.
- **Custom provider channel routing** - channel workflows now route
  custom-provider turns through the correct provider/runtime path.
- **Channel command support** - channel command handling moves into the Row-Bot
  package layout and gains focused coverage.
- **Workflow delivery defaults** - workflow/channel routing preserves approval
  and provider context across resumed turns.
- **Runtime status updates** - Row-Bot status tools and channel/runtime
  diagnostics now report Row-Bot naming and effective runtime state more
  consistently.

### Smart Skills & Skills Hub

- **Smart Skills activation** - adds skill activation logic for suggesting,
  enabling, disabling, and applying manual skills in chat context.
- **Slash command support** - adds slash-command infrastructure and tests for
  skill-aware chat commands.
- **Command palette skills** - command palette integration can surface skills and
  skill actions more directly.
- **Composer skill parity** - Designer and Developer chat composers gain access
  to shared skill and slash-command behavior.
- **Skills Hub marketplace** - adds a Skills Hub for browsing, detecting,
  importing, searching, and installing skills from supported sources.
- **Marketplace sources** - adds source adapters for GitHub, pasted Markdown, URL
  inputs, well-known skill indexes, and marketplace-style catalogs.
- **Import detection** - pasted or linked skill content can be detected and
  normalized before installation.
- **Search index** - Skills Hub includes local search/index helpers for browsing
  available skills.
- **Bundled skill updates** - bundled skills and tool guides are updated for
  Row-Bot naming and newer runtime behavior.
- **Skills tests** - adds broad tests for skills activation, Skills Hub sources,
  import detection, search, UI contracts, and slash commands.

### Realtime Voice

- **Realtime voice overhaul** - adds a new realtime voice runtime with provider
  interfaces, coordinator, client contracts, presenter state, and lifecycle
  helpers.
- **OpenAI realtime support** - adds OpenAI realtime provider/client pieces and
  tests.
- **Voice actions** - adds structured voice action handling so realtime voice can
  interact with Row-Bot behavior more safely.
- **Agent bridge** - realtime voice can bridge into agent/runtime behavior
  through a dedicated layer.
- **Cue policy** - adds conversational cue policy, speech policy, output
  coordination, and realtime event handling.
- **Local voice provider support** - adds local provider scaffolding for voice
  runtime selection.
- **Browser dispatch coverage** - tests cover realtime browser dispatch and
  voice event surfaces.
- **Voice UI lifecycle** - adds UI helpers for voice lifecycle and realtime event
  presentation.

### Approval Modes, Threads & Developer UX

- **Unified approval modes** - approval behavior is consolidated so chat,
  Developer, tools, and workflows can use clearer shared approval semantics.
- **Approval gate tooling** - adds approval-gate helpers for tool execution.
- **Thread rename** - conversations can be renamed and thread rename behavior is
  covered by tests.
- **Thread actions** - adds shared thread-action helpers and tests.
- **Developer grouping** - Developer/code threads are grouped and restored more
  cleanly from the sidebar.
- **Developer workspace state** - Developer UI, storage, thread context, and
  workspace contracts are updated for the new package layout and grouping
  behavior.
- **Sidebar refinements** - sidebar filtering and Developer grouping behavior are
  covered by focused tests.
- **Buddy avatar behavior** - default assistant avatar handling now respects
  selected Buddy identity more consistently.

### Windows Launch, Update & Startup Reliability

- **Launcher diagnostics** - launcher events now write timing and failure details
  to `launcher.log`.
- **Splash hardening** - Tk splash failures are logged, and visible Windows
  console splash fallback is opt-in instead of appearing unexpectedly.
- **Window picker hardening** - first-run picker behavior is hardened to avoid
  blank-console launch paths.
- **Packaged Windows Tk validation** - installer build logic now validates
  bundled Tk support in embedded Python.
- **Native dependency bundling** - Windows Tk smoke checks account for required
  native DLLs, explicit DLL directories, and bundled `zlib`.
- **Ollama startup gating** - batch-level Ollama auto-start is gated behind an
  explicit environment variable.
- **Update handoff helper** - Windows updates now use a detached handoff helper
  so Row-Bot can quit before the installer replaces files.
- **Startup hardening tests** - launcher, splash, update handoff, and startup
  hardening tests are expanded.
- **Packaged launch validation** - Windows installer fixes were verified through
  test-machine install and launch flows.

### Installers, Builds & Release Automation

- **Windows installer rename** - Inno Setup scripts now build Row-Bot branded
  Windows artifacts.
- **Windows embedded runtime fixes** - embedded Python packaging now copies and
  validates required native pieces for Tk and startup smoke checks.
- **macOS packaging fixes** - macOS build scripts understand Row-Bot app naming,
  source layout, and package payload paths.
- **Linux packaging fixes** - Linux build scripts create required package payload
  parent directories and install into the Row-Bot command/data layout.
- **Release workflow updates** - GitHub Actions release workflow now reads
  version metadata from the package layout and builds Row-Bot artifacts.
- **Notarization workflow updates** - notarization submit/check workflows are
  updated for Row-Bot artifact names.
- **Manifest updates** - release manifest helpers and SHA manifest scripts are
  updated for the new artifact contract.
- **Installer docs** - installer README and release docs now document Row-Bot
  artifact names and install behavior.
- **Public site bridge** - public download links temporarily point at the
  published `v3.23.1` Thoth artifacts until v4 artifacts are published.

### Tests & Release Validation

- **Full rebrand audit** - tracked references were audited so remaining legacy
  names are limited to historical release notes, deferred public website
  handoff, and intentional migration compatibility.
- **Compile validation** - source, scripts, and tests were compile-checked after
  rebrand/source-layout work.
- **Full pytest pass** - full test suite passed for release validation, with only
  known warnings/skips and one non-fatal Windows notification thread
  exception after summary.
- **App smoke pass** - `scripts/smoke_app.py` passed against the Row-Bot package
  layout.
- **Focused regression suites** - provider, skills, migration, startup,
  packaging, voice, channel routing, and source-layout tests were added or
  expanded.
- **Live provider validation** - MiniMax live discovery was tested through
  Row-Bot's actual provider system against the real API.
- **Installer validation** - Windows, Linux, and macOS installer build issues
  found during prerelease testing were fixed before final release readiness.
### Breaking Changes And Caveats

- **Manual major-version upgrade** - existing 3.x users should manually install
  Row-Bot v4 for the major rebrand jump. Pre-v4 updater clients expect the old
  Thoth artifact and manifest contract.
- **New data locations** - Row-Bot uses new Row-Bot data paths. Legacy Thoth data
  is copied, not moved.
- **Legacy plugin metadata** - plugins should declare `min_row_bot_version`.
  Legacy plugin manifests are repaired where possible during migration.
- **Artifact names changed** - release assets now use Row-Bot names. Do not
  publish duplicate legacy-named v4 artifacts.
- **Provider discovery depends on APIs** - live model discovery can only reflect
  what providers return through their current APIs.
- **First launch may migrate data** - first v4 launch over a 3.x install can take
  longer while Row-Bot copies and repairs legacy data.

### Files Changed

| File | Change |
|------|--------|
| `src/row_bot/brand.py`, `src/row_bot/runtime_paths.py`, `src/row_bot/version.py`, `static/`, `docs/row_bot_*`, `row-bot.ico` | Row-Bot brand constants, runtime path helpers, version metadata, icons, glyphs, favicon, and docs imagery |
| `src/row_bot/migration/row_bot_legacy_rebrand.py`, `src/row_bot/ui/post_migration.py`, `tests/test_row_bot_legacy_rebrand.py`, `tests/test_post_migration_notice.py`, `tests/test_plugin_manifest_rebrand.py` | Copy-first legacy migration, migration notices, plugin manifest repair, and rebrand compatibility coverage |
| `app.py`, `launcher.py`, `src/row_bot/app.py`, `src/row_bot/launcher.py`, `src/row_bot/__init__.py`, `docs/SOURCE_LAYOUT.md` | Source-layout migration into the `row_bot` package, launcher/app package entry points, and source-layout documentation |
| `src/row_bot/providers/opencode.py`, `src/row_bot/providers/catalog.py`, `src/row_bot/providers/custom.py`, `src/row_bot/providers/model_catalog.py`, `src/row_bot/providers/selection.py`, `src/row_bot/providers/transports/openai_compatible.py` | OpenCode providers, MiniMax live discovery, stale model cleanup, custom endpoint reasoning/vision fixes, and catalog/provider selection updates |
| `src/row_bot/skills_activation.py`, `src/row_bot/slash_commands.py`, `src/row_bot/skills_hub/`, `src/row_bot/ui/chat_composer_extras.py`, `src/row_bot/ui/chat_components.py` | Smart Skills activation, slash commands, Skills Hub marketplace/import/search support, and shared composer skill controls |
| `src/row_bot/voice/`, `src/row_bot/ui/voice_lifecycle.py`, `src/row_bot/ui/voice_realtime_events.py` | Realtime voice runtime, providers, coordinator, agent bridge, action handling, cue/speech policy, and UI event lifecycle |
| `src/row_bot/approval_policy.py`, `src/row_bot/tools/approval_gate.py`, `src/row_bot/threads.py`, `src/row_bot/ui/thread_actions.py`, `src/row_bot/developer/`, `src/row_bot/ui/sidebar.py` | Unified approval modes, approval gates, thread rename/actions, Developer grouping, workspace state, and sidebar refinements |
| `src/row_bot/channels/`, `src/row_bot/tools/row_bot_status_tool.py`, `src/row_bot/ui/status_bar.py` | Channel workflow custom-provider routing, channel commands, Row-Bot status reporting, and Buddy avatar fallback behavior |
| `src/row_bot/update_handoff.py`, `src/row_bot/startup_diagnostics.py`, `installer/launch_row_bot.bat`, `installer/launch_row_bot.vbs`, `installer/build_installer.ps1` | Windows update handoff, startup diagnostics, renamed launch scripts, splash/picker hardening, embedded Tk validation, and native DLL bundling |
| `installer/row_bot_setup.iss`, `installer/build_linux_app.sh`, `installer/build_mac_app.sh`, `installer/build_mac_release.sh`, `installer/install-linux.sh`, `installer/README.md` | Row-Bot Windows, Linux, and macOS packaging, install command naming, source-layout payload handling, and installer documentation |
| `.github/workflows/release.yml`, `.github/workflows/notarize-submit.yml`, `.github/workflows/notarize-check.yml`, `.github/workflows/update-manifest.yml`, `scripts/app_payload_manifest.py`, `scripts/append_sha_manifest.py`, `scripts/cut_release.py` | Release workflow, notarization, update manifest, payload manifest, SHA manifest, and release helper updates |
| `README.md`, `CONTRIBUTING.md`, `docs/RELEASING.md`, `docs/ARCHITECTURE.md`, `docs/CNAME`, `docs/index.html` | Public docs, release docs, architecture docs, Pages domain, and website updates |
| `tests/`, `pytest.ini`, `scripts/smoke_app.py`, `scripts/skills_hub_live_import_matrix.py` | Expanded regression coverage for rebrand, migration, providers, skills, voice, packaging, startup hardening, source layout, and app smoke validation |

## v3.23.1 - Custom Endpoint Tool-Calling Hotfix

This hotfix repairs custom OpenAI-compatible endpoint tool calling for local servers such as LM Studio. Streamed tool-call fragments are now assembled before execution, malformed empty-name fragments are dropped, custom endpoint tool turns fall back to non-stream unless streamed tool calling has been explicitly probed, and endpoint status labels now distinguish local custom endpoints from Ollama.

## v3.23.0 — Provider Runtime, Memory Recall & UI Performance Hardening

This release hardens the runtime paths that were expanded in v3.22.0. The headline work is **provider compatibility**: Thoth now preserves provider-qualified model identity end to end, routes incompatible models into a safer chat-only path, probes custom OpenAI-compatible endpoints before trusting tool support, and normalizes tricky provider transcripts before replay. It also ships a major **memory recall uplift**, with deterministic bounded recall, lexical and graph-expanded candidates, audit metadata, review states, and provenance surfaces. Around that, v3.23.0 makes large transcripts and Settings screens lighter, adds task database recovery, improves local/self-hosted setup, and expands regression coverage around real provider behavior.

### Provider Runtime & Custom Endpoints

- **Provider-qualified model identity** — model choices now keep their provider identity across Settings, catalog pinning, defaults, thread overrides, status displays, setup wizard choices, and runtime construction.
- **No accidental OpenRouter fallback** — unknown bare model IDs no longer silently route to OpenRouter when the original provider cannot be inferred.
- **Runtime readiness routing** — provider/runtime checks now distinguish full agent mode, chat-only mode, and blocked configurations before a broken run starts.
- **Context-window guardrails** — small context windows block agent mode with clearer guidance, while medium windows can use chat-only mode when tool schemas would not fit reliably.
- **Unified context policy** — local, cloud, and custom endpoint context caps now flow through one policy path with model maximums, user caps, and request-time context parameters where supported.
- **Context cache invalidation** — changing local or cloud context settings clears stale LLM clients so subsequent turns use the new limits.
- **Custom endpoint profiles** — OpenAI-compatible endpoints can use profile behavior for common local and proxy servers such as LM Studio, vLLM, llama.cpp, LocalAI, LiteLLM, SGLang, oMLX-style servers, and generic OpenAI-compatible backends.
- **Custom endpoint probing** — self-hosted endpoints can be probed for catalog availability, streaming support, tool-call behavior, and model compatibility, with probe results persisted for later readiness decisions.
- **Native metadata discovery** — LM Studio and llama.cpp metadata paths are used when available to discover context windows and native tool support more accurately.
- **No-auth endpoint support** — local endpoints that do not require API keys can refresh catalogs without unnecessary secret lookups.
- **OpenAI-compatible transport** — adds a dedicated transport for custom OpenAI-compatible chat, streaming, tool serialization, tool-call chunks, reasoning fields, runtime context overrides, and clearer HTTP error messages.
- **Unsupported payload cleanup** — custom endpoint profiles can drop unsupported parameters such as tools, tool choice, parallel tool calls, reasoning, response formats, or tool history when a backend cannot accept them.
- **Tool-call recovery** — local models that emit tool-call envelopes as text or reasoning can be recovered into structured tool calls when safe.
- **Reasoning-only response handling** — reasoning-only outputs after successful tool calls can be promoted into final visible content, while reasoning-only failures after tool errors produce actionable errors instead of silent empty replies.
- **Custom tool validation repair** — local/custom providers can receive a repair message when a tool call misses required fields such as `query`, reducing dead-end schema failures.
- **Ollama tool probing** — unknown or uncertain local Ollama models can be promoted to agent mode only after a real tool round-trip succeeds.
- **Ollama launch cleanup** — the launcher now starts Ollama only when saved Brain or Vision settings actually need local Ollama, and `--no-ollama` forces the skip.
- **Ollama reasoning behavior** — Ollama reasoning is enabled only for detected reasoning models instead of being forced globally.
- **Vision provider refs** — local Vision calls strip provider-qualified Ollama refs at the runtime edge while provider/cloud refs still route through the correct path.
- **Designer runtime readiness** — Designer text refinement and speaker-note generation now use the active model override and verify that the selected model is agent-ready.

### Chat-Only Runtime & Transcript Compatibility

- **Chat-only runtime path** — non-tool or tool-incompatible models can answer normal chat without building the full tool graph.
- **Compact chat-only prompt** — chat-only mode uses a smaller prompt that avoids implying tools, workflows, or task actions are available.
- **Tool-free history shaping** — prior tool turns are summarized for chat-only context without replaying full tool bodies or invalid protocol shapes.
- **Chat-only streaming persistence** — chat-only responses stream and persist through the normal conversation paths.
- **Runtime surface tagging** — chat, channels, workflow approvals, Designer, and forced agent surfaces now tag their runtime mode so provider readiness can make the right routing decision.
- **Provider transcript diagnostics** — model-facing transcripts are inspected for invalid tool calls, duplicate tool IDs, orphan tool results, and reasoning-field hazards.
- **Transcript normalization** — provider-facing messages drop no-op assistant turns, strip invalid tool calls, rewrite duplicate tool-call IDs, drop orphan tool results, and remove unsafe reasoning fields for custom-tool artifacts.
- **Thinking retention** — non-empty thinking/reasoning text is preserved through streaming, reattach, persisted transcript rendering, and final message display.
- **Reasoning-only final guard** — reasoning-only chunks are no longer mistaken for final assistant content when there is no visible answer.
- **Checkpoint transcript loading** — transcript loading can read checkpoint messages and token usage without importing or constructing the agent graph.
- **Legacy checkpoint repair** — checkpoint version values are normalized when older integer versions are encountered.
- **Detached stream finalization** — detached clients can finalize with scoped transcript refreshes instead of rebuilding the full main UI.
- **Optimistic message preservation** — user messages remain visible during detached finalize and reconnect flows.

### Memory Recall & Knowledge Audit

- **Bounded auto-recall policy** — Agent turns now use deterministic memory recall with query building, context-aware token budgeting, scoring, filtering, and trace output.
- **Hybrid recall candidates** — recall combines semantic search, FTS5 lexical search, keyword fallback, and graph-neighbor expansion.
- **Graph-expanded recall** — strong seed memories can pull in related graph nodes with relation confidence and hop metadata.
- **Recall-safe candidate retrieval** — candidate inspection no longer mutates recall timestamps until the final selected memories are injected.
- **Recall reinforcement** — selected memories are touched with `recalled_at` and recall-count metadata after they are actually used.
- **Memory tier scoring** — recall ranks core, semantic, episodic, and resource memories differently based on source, confidence, evidence, recency, and query fit.
- **Status-aware filtering** — archived, needs-review, superseded, stale, weak, greeting-only, runtime-status, and unanchored resource memories are filtered out of normal auto-recall.
- **Recall traces** — recent recall decisions are written to a compact trace file for debugging why memories were included or rejected.
- **FTS5 memory index** — knowledge graph entities now maintain a lexical search index for faster exact/keyword recall.
- **Memory evolution helpers** — new integrity helpers normalize status, tier, confidence, evidence, source context, manual edits, review state, superseding, archival, and journal entries.
- **Memory review states** — memories can now be active, needs review, superseded, or archived without losing the underlying entity.
- **Audit metadata** — extracted, document-derived, wiki-synced, and manually edited memories preserve stronger provenance, confidence, evidence, and source context.
- **Conflict handling** — extraction can mark conflicting memories for review instead of overwriting high-authority user facts.
- **Low-confidence relation filtering** — background extraction skips weak inferred relations instead of adding noisy graph edges.
- **Extraction journal** — memory extraction records run summaries, per-thread details, skipped relations, and extraction outcomes.
- **Resource hub memories** — document extraction creates or updates resource-style hub memories with provenance and audit fields.
- **Wiki sync provenance** — wiki vault sync preserves audit/status metadata and appends memory-evolution journal entries.
- **Knowledge audit UI** — Settings and entity editor surfaces now expose audit badges, filters, review queues, recall traces, and evolution journal entries.
- **Entity review actions** — individual memories/entities can be archived, marked for review, superseded, restored to active, or marked as user-modified from the editor.
- **Memory tool output** — memory search/list/save/update output now includes IDs, status, confidence, tier, and recall-aware results so agents can modify the right memory.

### UI Performance & Transcript Loading

- **UI performance utilities** — adds generation tokens, timed UI sections, slow-section logging, and safe UI callback/task wrappers.
- **Bounded transcript windows** — large conversations render a bounded visible window with an explicit load-earlier path instead of rebuilding every message at once.
- **Async model picker cache** — model picker options are cached and refreshed asynchronously so chat inputs can appear quickly.
- **Model surface placeholders** — chat can render lightweight model/provider placeholders while detailed model status resolves in the background.
- **Generation-safe token counters** — token counter updates are debounced and ignored when they belong to an older render generation.
- **Lazy Home panels** — Home tab panels defer heavier Developer, Designer, Knowledge, and Activity work until opened.
- **Coalesced status refreshes** — Home status pill refreshes are cached and coalesced to reduce repeated expensive checks.
- **Settings generation guards** — Settings tab renders use generation tokens and local error boundaries so stale async work cannot overwrite newer UI.
- **Deferred Settings tabs** — heavier Settings tab content is scheduled lazily instead of blocking the shell.
- **Lazy Knowledge sections** — memory browsing, audit details, relationship loading, recall traces, and journal rows load on demand.
- **Off-UI-loop entity saves** — entity editor saves run off the UI loop and refresh Knowledge state in staged steps.
- **Render instrumentation** — graph chat, streaming, Mermaid rendering, text embeds, transcript rendering, and blank-thread startup now include performance instrumentation.
- **Performance harness** — adds a local harness for profiling real transcripts and blank-thread shells.

### Task Database Recovery

- **Shared data path helpers** — local database paths now resolve through a shared data-path module for tasks, memory, threads, and diagnostics.
- **Task schema validation** — startup/task operations validate required tables and columns before use.
- **In-place schema repair** — partial task databases can be repaired in place while preserving existing rows when possible.
- **Corrupt DB recovery** — corrupt task databases are backed up and recreated with a clean schema.
- **Schema retry wrappers** — task operations retry once after repairing schema-related SQLite errors.
- **Malformed migration tolerance** — workflow-to-task migration skips malformed legacy rows after the destination schema exists.
- **Launcher recovery commands** — `launcher.py --reset-tasks-db`, `--reset-db`, and `--restore-data` can back up and recreate local SQLite stores.
- **WAL/SHM backup coverage** — task, memory, and thread DB backup/restore handles SQLite companion files.
- **Support diagnostics** — Home, Command Center, and `thoth_status` show task-schema state, recovery guidance, last repair, and schema errors.

### Tools, Channels & Runtime Reliability

- **Channel runtime routing** — Telegram, WhatsApp, Discord, Slack, and SMS now mark channel turns as channel/auto runtime, while approval resumes force agent mode.
- **Approval resume routing** — channel approval resumes explicitly request agent mode so tool continuations do not fall into chat-only routing.
- **Wikipedia HTTPS endpoint** — the Wikipedia tool forces the legacy client onto the HTTPS API endpoint.
- **Wikipedia recoverable errors** — upstream JSON/API failures now return a recoverable tool result that tells the agent not to retry the same query blindly.
- **Wikipedia usage guidance** — the tool description now steers broad conceptual questions away from unnecessary encyclopedia lookups.
- **Thoth Status model reporting** — status output reports the effective runtime model/mode more accurately.
- **Thoth Status task reporting** — scheduled-task status now includes schema diagnostics before listing configured tasks.
- **Command Center recovery copy** — task-schema failures point users toward the new launcher recovery command.

### Tests & Release Checks

- **Provider readiness coverage** — tests cover agent/chat-only/block routing, context floors, cached capability snapshots, OpenRouter metadata, Ollama probing, and custom endpoint probing.
- **Custom provider coverage** — tests cover profiles, no-auth endpoints, native metadata discovery, streaming probes, context overrides, and setup wizard payloads.
- **OpenAI-compatible transport coverage** — tests cover request payloads, tool calls, streaming, reasoning-only finals, unsupported parameters, and provider error handling.
- **Provider selection coverage** — tests cover provider-qualified refs, duplicate model IDs across providers, Ollama refs, Quick Choices, and stale capability refresh.
- **Chat-only and transcript coverage** — tests cover chat-only streaming, forced agent surfaces, checkpoint transcript loading, checkpoint version repair, detached finalize, and thinking retention.
- **Memory recall coverage** — tests cover auto-recall scoring, filtering, graph expansion, recall traces, evolution helpers, audit helpers, and memory extraction metadata.
- **UI performance coverage** — tests cover generation tokens, safe UI callbacks, bounded transcript windows, lazy Knowledge surfaces, staged refreshes, and performance harness wiring.
- **Task recovery coverage** — tests cover empty data dirs, partial schemas, corrupt DB recreation, migration tolerance, launcher reset/restore args, and DB-family backup.
- **Tool/runtime regressions** — tests cover Wikipedia recovery, Vision provider refs, Designer routing, Home performance, model picker regressions, and opt-in live provider matrix behavior.
- **Live provider marker** — adds a `live_provider` pytest marker for real configured-provider calls that remain opt-in.

### Release Notes & Risk Notes

- **Custom endpoint compatibility depends on the server** — profiles and probes improve behavior for common OpenAI-compatible servers, but local/proxy backends can still vary in tool syntax, streaming behavior, and context parameter names.
- **Chat-only mode is intentionally limited** — models routed to chat-only mode can answer normal conversation but should not be expected to run tools, workflows, or structured agent actions.
- **Memory recall is more selective** — archived, superseded, weak, or unanchored memories may stop appearing automatically; users can still review and restore memory state from Knowledge surfaces.
- **Task DB recovery backs up before reset** — recovery commands preserve old SQLite files under the local recovery directory, but reset flows can remove active scheduled-task rows from the live DB until restored.
- **Live provider tests are opt-in** — the new live matrix is useful for release validation with configured credentials, but it is not part of the normal offline unit suite.

### Files Changed

| File | Change |
|------|--------|
| `agent.py`, `models.py`, `prompts.py`, `threads.py` | Runtime readiness routing, chat-only execution, provider transcript normalization, thinking retention, context policy usage, and checkpoint transcript helpers |
| `providers/custom.py`, `providers/readiness.py`, `providers/resolution.py`, `providers/runtime.py`, `providers/selection.py`, `providers/tool_protocol.py`, `providers/transports/openai_compatible.py`, `providers/ollama.py` | Provider-qualified resolution, custom endpoint profiles/probes, OpenAI-compatible transport, Ollama probing/reasoning behavior, context overrides, and tool validation repair |
| `ui/setup_wizard.py`, `ui/provider_settings.py`, `ui/model_catalog.py`, `vision.py`, `designer/ai_content.py` | Custom endpoint setup fields, provider-qualified setup selections, async model-picker behavior, Vision provider-ref routing, and Designer model readiness |
| `memory_policy.py`, `memory_evolution.py`, `knowledge_graph.py`, `memory.py`, `memory_extraction.py`, `document_extraction.py`, `wiki_vault.py`, `tools/memory_tool.py` | Bounded recall policy, lexical/graph recall candidates, memory audit metadata, evolution journal, extraction provenance, and memory tool output |
| `ui/knowledge_audit.py`, `ui/entity_editor.py`, `ui/settings.py`, `ui/graph_panel.py` | Knowledge audit helpers, entity review actions, lazy Knowledge settings surfaces, recall traces, and memory evolution journal UI |
| `ui/performance.py`, `ui/transcript.py`, `ui/chat.py`, `ui/chat_components.py`, `ui/render.py`, `ui/streaming.py`, `ui/home.py`, `ui/status_bar.py`, `ui/command_center.py` | UI performance instrumentation, bounded transcript rendering, detached finalize improvements, async picker loading, lazy Home panels, cached status refresh, and task recovery copy |
| `tasks.py`, `data_paths.py`, `launcher.py`, `tools/thoth_status_tool.py` | Task DB schema validation/repair, recovery commands, data path helpers, backup/restore support, and support diagnostics |
| `channels/approval.py`, `channels/telegram.py`, `channels/whatsapp.py`, `channels/discord_channel.py`, `channels/slack.py`, `channels/sms.py` | Runtime surface tagging for channel turns and approval resumes |
| `tools/wikipedia_tool.py` | HTTPS API endpoint forcing, recoverable Wikipedia errors, and safer tool usage guidance |
| `scripts/reasoning_completion_harness.py`, `scripts/ui_performance_harness.py`, `pytest.ini`, `tests/` | Reasoning/runtime harnesses, UI performance harness, live-provider marker, and focused regressions for provider runtime, memory recall, UI performance, task recovery, transcript loading, Vision, and Wikipedia |

---

## v3.22.0 — Developer Studio, Custom Tools, Workflow Delivery & Stability Overhaul

This release turns Thoth into a broader **workbench for chat, workflows, code, documents, and user-built tools**. The headline feature is **Developer Studio**: a Codex-style coding workspace for connecting local Git repositories, reviewing code, planning and applying changes, running tests, preparing PRs, and working inside an optional Docker shadow sandbox. It also adds **Custom Tools**, letting users turn GitHub repos or local folders into reusable Thoth tools through a guided or conversational flow. Around that, v3.22.0 substantially improves workflow delivery defaults, Home status visibility, Settings organization, onboarding, model catalog performance, embedding provider choice, chat tool traces, and app stability diagnostics.

### Developer Studio

- **Developer workspace surface** — adds a new Developer home tab for code workspaces, recent repos, explicit local-folder linking, explicit clone destinations, and code-thread restoration from the sidebar.
- **Code threads** — Developer conversations are marked as code threads, reopen directly into Developer Studio, keep workspace context, and preserve code-specific state separately from normal chat and Designer threads.
- **Repository context injection** — Developer turns receive compact, authoritative workspace context including repo path, branch, dirty state, remote URL, top-level files, approval mode, execution mode, and shell guidance, without showing that context in the user message.
- **Codex-style approval modes** — Developer Studio supports coding approval modes such as read-only, ask before changes, auto edit, and agent run. The mode is changeable at any time and reflected in the Developer Inspector safety policy.
- **Developer-native tools** — adds workspace-scoped tools for repo info, file listing, file reads, search, git status, branch create/switch, commit, push, fast-forward merge, diffs, todos, detected test commands, shell commands, patch preview/apply, file writes, sandbox imports, and agent-owned change reverts.
- **Developer skills and tool guides** — adds Developer-focused bundled skills for coding, review, PR prep, and Custom Tools, plus a concise Developer tool guide. These are wired for Developer context instead of bloating normal chat by default.
- **Developer todo planning** — adds persistent visible todos for coding threads, with status updates surfaced in the inspector so long coding jobs can keep a checkpointed plan.
- **Developer Inspector** — adds a right-side Developer Inspector with Overview, Safety Policy, Sandbox, Todos, Changes, Files, Agent Changes, Tests, and GitHub/PR sections.
- **Live inspector snapshots** — the inspector refreshes from debounced background snapshots instead of full UI rebuilds, preserving expanded sections and reducing disconnect/crash risk during long runs.
- **Resizable inspector** — the Developer Inspector can be widened for diffs, files, and test output without crowding the main chat.
- **File tree view** — the Files section renders a tree-style repo view instead of a flat label list, making larger repos easier to scan.
- **Diff and change review** — changed files show added/removed line counts, per-file diffs, and agent-owned change sets.
- **Safe revert support** — agent-owned edits are recorded and can be reverted when files have not drifted.
- **GitHub CLI integration** — Developer Studio detects `gh` from common Windows install paths and gates PR/push operations through Developer approval policy.
- **Long coding turn budget** — Developer Studio now gets its own recursion/step budget, separate from normal chat and workflows, with Developer-specific wind-down prompts that checkpoint progress instead of failing with a generic tool-loop message.

### Docker Sandbox

- **Optional Docker execution mode** — Developer workspaces can run commands in a Docker shadow copy instead of the real repo folder.
- **Persistent sandbox container** — Docker Sandbox uses a persistent per-workspace container and shadow workspace, so repeated commands share the same sandbox state until cleaned or rebuilt.
- **Import-gated edits** — changes made in Docker Sandbox are recorded as pending patches and only affect the real repo after explicit import.
- **Network policy** — Docker Sandbox can run with network off, ask, or on. Network commands and package installs are blocked early when network is off.
- **Sandbox image selection** — users can choose the Docker image for a workspace; changing it cleans the current sandbox copy before the next Docker command.
- **Sandbox process controls** — long-running sandbox processes can be started and stopped through Developer tooling.
- **Clear Docker startup errors** — stopped Docker Desktop, missing images, and credential-helper failures now produce actionable messages instead of raw pipe/file-not-found errors.
- **Local fallback remains available** — users who do not want Docker can keep using local execution with the existing Developer approval policy.

### Custom Tools

- **Custom Tools product surface** — Developer home now includes a Custom Tools area separate from code workspaces, with cards for created tools, commands, test output, enablement, promotion, and removal.
- **Guided Custom Tool wizard** — adds a Source -> Inspect -> Test -> Enable flow for turning a repo URL, local folder, or current workspace into a reusable Thoth tool.
- **Conversational Custom Tool Builder** — adds one agent-facing `custom_tool_builder` utility so users can ask Thoth to inspect a repo, draft commands, refine them, create the tool, and promote it without manually writing a manifest.
- **LLM-assisted command proposals** — Custom Tool creation can use a lightweight model pass to infer useful read-only commands from a repository, with deterministic fallback when AI analysis is unavailable.
- **Safety validation** — proposed Custom Tool commands are validated for dangerous shell patterns, unreviewed network use, write operations, and missing query placeholders.
- **One-time command tests** — Custom Tools can be tested before enablement; local/read-only commands can run directly, while network or riskier commands route through the normal approval policy.
- **Promotion to normal chat** — tested Custom Tools can be promoted into the plugin/tool surface and optionally made available in normal chat through the Utilities toggle.
- **Plugin integration** — promoted Custom Tools register as synthetic plugin tools, appear in plugin/tool management, and can be disabled or removed safely.
- **Source transparency** — Custom Tool cards show source URL, local install path, version, command count, availability, and enablement state.
- **Terminology cleanup** — user-facing UI uses “Custom Tool” instead of the earlier “capsule” wording.

### Workflow Delivery & Workflow Console

- **Workflow-level delivery defaults** — adds a default delivery channel selector for background workflows so new workflows do not default to every channel.
- **Multi-channel defaults** — default delivery can target multiple configured channels while every workflow still always reports run status to the web app.
- **Per-workflow overrides** — workflows can inherit the global default or keep a specific override; changing the global default updates only workflows tied to default.
- **No extra LLM delivery pass** — delivery defaults reuse existing workflow outputs instead of adding an extra model call.
- **Delivery UI polish** — the workflow delivery control was moved and restyled so it no longer reads as part of the multi-select label.
- **Collapsible workflow console** — the right workflow console can collapse/expand, persists its state, and works in browser and pywebview.
- **Approval attention state** — collapsed workflow console shows an attention state when a workflow approval is waiting.
- **Workflow console compact badges** — collapsed state shows compact badges for running workflows, approvals, and insights while expanded state keeps the normal console layout.
- **Recent and upcoming runs** — workflow console surfaces running, approvals, upcoming scheduled runs, quick launch, and recent runs in a denser layout.
- **Workflow Buddy sync** — Buddy state now clears correctly after workflow approval/denial, timeout, stop, cancel, and successful completion.

### Home Status & Buddy Reliability

- **Expanded Home health bar** — Home status now includes compact icon pills for Ollama, active model, cloud API, tunnel, Gmail OAuth, Calendar OAuth, X OAuth, workflows, knowledge, wiki vault, documents, search, skills, tracker, Buddy, MCP, plugins, network, tools, disk, threads DB, FAISS index, Dream Cycle, TTS, and logging.
- **Accurate document/vector status** — document status pills now use the same indexed-file/vector metadata path as Settings.
- **MCP and plugin visibility** — Home status now covers MCP and plugin health instead of only older core checks.
- **Sleek icon-only pills** — status pills use compact icons with hover tooltips, plus amber/red warning indicators for degraded states.
- **Background progress inside status bar** — document extraction and Buddy generation progress remain inside the Home status area while the icon row stays compact.
- **Buddy state machine cleanup** — Buddy state transitions are more deterministic around workflow approvals, denials, pending states, and workflow endings.
- **Desktop overlay focus behavior** — desktop Buddy more reliably appears when the app is minimized or unfocused and hides when the app returns to focus.

### Chat, Streaming & Tool Traces

- **Shift+Enter newline fix** — Shift+Enter now inserts a newline in chat inputs instead of sending the message, matching normal chat app behavior.
- **Input-level model picker** — the main chat model selector moved into the chat input area to match Designer and reduce top-bar clutter.
- **Cloud/privacy banner refresh** — the banner updates when the model changes from the input picker.
- **Grouped tool calls** — repeated tool calls of the same type are grouped into a single expandable trace instead of flooding the transcript with long repeated lists.
- **Balanced browser traces** — browser automation traces are less screenshot-heavy by default while still preserving final visual context when useful.
- **Live tool-call rendering fixes** — tool-call counts and grouped trace state update during streaming instead of only after a later message or reload.
- **Detached stream recovery** — long streams that detach because the client disconnects now persist media and refresh the transcript without forcing full chat rebuilds.
- **Inline approval backup** — Developer approvals also render inline in the active thread when modal/dialog context is unavailable, reducing hidden approval states.
- **NiceGUI timer hardening** — safe one-shot and polling timer helpers avoid creating UI from deleted slots or disconnected clients.

### Settings & Onboarding

- **Settings information architecture cleanup** — window mode moved from System to Preferences, Dream Cycle moved from Knowledge to Preferences, and tunnel settings moved from Channels to System.
- **Settings polish pass** — remaining settings tabs were updated toward the denser Models/Providers/Buddy style, including Utilities, Search, Tracker, Documents, Voice, Vision, Knowledge, System, and related tabs.
- **Model settings cache path** — Settings can render model selectors from cached catalog data while catalog refresh runs in the background.
- **Single catalog refresh concept** — manual refresh is exposed as one model-catalog action instead of many provider-specific refresh buttons.
- **Provider-first onboarding** — first-run onboarding now starts with model/provider choice before migration and setup checklist steps.
- **Setup Center** — adds a resumable setup center reachable from the sidebar hello button, covering model/provider, migration, memory/docs, workflows, Designer, channels, voice, and related setup.
- **Cleaner onboarding copy** — onboarding removes excessive explanatory text, uses quick setup actions, and routes users to Settings only where deeper configuration is needed.
- **All provider coverage** — first setup includes the current provider family, including ChatGPT / Codex, API-key providers, Ollama/local, custom endpoints, and newer providers.
- **Default workflow templates** — seeds five disabled real-world starter workflows, with three simpler and two advanced examples, so nothing runs on a schedule without user permission.
- **Updated welcome message** — first-run welcome and starter prompts now reflect current Thoth features such as workflows, Designer, Developer, channels, documents, memory, voice, and Custom Tools.

### Models, Providers & Embeddings

- **Provider-qualified model selection** — model choices now preserve provider identity across settings, catalog pinning, defaults, thread overrides, status displays, and runtime construction, preventing local/custom models from silently falling back to OpenRouter.
- **Custom endpoint compatibility profiles** — OpenAI-compatible endpoints now include profile behavior for oMLX, LM Studio, vLLM, llama.cpp, LocalAI, LiteLLM, SGLang, and generic servers, including message normalization, unsupported tool-parameter dropping, and profile-aware context handling.
- **Context override consistency** — local and provider context caps now apply through one policy path, cap to known model/provider maximums, invalidate stale override clients when changed, and pass request-time context parameters for custom endpoints that support them.
- **Non-tool local model guardrails** — native Ollama agent chat now rejects unsupported non-tool models before a broken run, while non-tool custom OpenAI-compatible profiles flatten tool history and omit tool payloads for better server compatibility.
- **Ollama Cloud support** — adds Ollama Cloud as a provider path with direct cloud API transport and support for Ollama daemon cloud-tagged models.
- **Ollama daemon catalog improvements** — installed local models, cloud-tagged local daemon models, library models, families, vision capability, tool capability, and embedding markers are handled more consistently.
- **Ollama vision support paths** — vision-capable Ollama models can be represented through both daemon and direct cloud paths where metadata supports it.
- **Background model catalog cache** — provider and Ollama catalog rows are refreshed in the background and cached for faster Settings loads.
- **Catalog age and refresh state** — model catalog refresh state, cache age, and warnings are tracked for diagnostics and UI display.
- **Provider refresh log noise cleanup** — noisy but non-fatal provider refresh states are preserved without replacing working defaults.
- **Codex SSE diagnostics** — Codex Responses streaming logs start, first delta, completion, and incomplete-stream states more clearly.
- **Configurable embedding providers** — embeddings can now be configured separately from chat models.
- **Local embedding choices** — adds local embedding provider configuration around Qwen, Nomic, and Mixedbread/MXBAI-style models.
- **Cloud embedding option** — supports optional cloud embedding providers with privacy warning copy in Settings.
- **Embedding metadata** — vector stores record embedding provider/dimension metadata and can detect stale indexes when the embedding config changes.
- **Embedding memory release** — heavyweight document and memory extraction paths release cached embedding resources afterward to reduce memory pressure.
- **Document dependency fixes** — adds missing document/embedding support dependencies needed by Markdown and local embedding flows.
- **YouTube transcript packaging** — packages `youtube-transcript-api` so the YouTube transcript tool works in installed builds, not only on the build machine.

### Stability, Startup & Shutdown

- **Stability monitor module** — adds crash reports, UI callback error reports, client-side error capture, asyncio exception handling, thread/unraisable hooks, memory snapshots, and event-loop lag logging.
- **Settings crash diagnostics** — model settings load, collect, and render phases log timings and memory snapshots so large-provider crashes are easier to diagnose.
- **Startup sequencing** — startup now updates splash/status through cached model catalog loading, workflow scheduler start, MCP startup, plugin load, channel migration/autostart, tunnel startup, and knowledge graph load.
- **Clean shutdown work** — app shutdown now attempts ordered channel, tunnel, MCP, and scheduler cleanup to reduce locked log files and lingering processes.
- **Channel credential migration** — channel credentials are migrated into a channel-specific keyring path while preserving legacy fallback if migration fails.
- **Channel status recovery** — channel auth status reporting distinguishes running channels from empty UI fields and legacy keyring fallback.
- **Ngrok log noise handling** — tunnel info logs were reviewed and kept non-fatal while startup/status copy clarifies tunnel state.
- **Windows installer channel inclusion** — installer regressions now ensure new channel auth files are included.
- **Linux native baseline guard** — Linux package builds scan native libraries for unsupported CPU baselines before release upload.

### Tests & Release Checks

- **Developer Studio coverage** — adds phased Developer Studio tests covering workspace setup, approval policy, Git safety, context injection, UI wiring, todos, diffs, tools, Custom Tools, Docker Sandbox, GitHub/PR helpers, and recursion budget.
- **Workflow delivery coverage** — tests default delivery inheritance, overrides, and web-app delivery guarantees.
- **Channel auth coverage** — tests channel keyring migration, fallback, and packaging inclusion.
- **Chat UI coverage** — tests Shift+Enter behavior, grouped tool traces, browser trace behavior, and streaming refresh contracts.
- **Onboarding coverage** — tests setup wizard/center ordering, provider coverage, and starter workflow seeding.
- **Embedding coverage** — tests embedding config, metadata, stale-index detection, and provider switching.
- **Model catalog coverage** — tests background cache shape, refresh behavior, and Ollama/cloud catalog rows.
- **Settings contract coverage** — tests tab moves, section labels, providers guide placement, tunnel relocation, and cloud banner expectations.
- **Home status coverage** — tests expanded status checks, workflow console collapse state, Buddy state transitions, and status accuracy.
- **Stability coverage** — tests performance/stability diagnostics, safe timer behavior, detached stream refresh, and callback error handling.
- **Packaging coverage** — tests YouTube transcript dependency packaging, channel auth store inclusion, Linux native baseline guard, and Windows installer file coverage.
- **Current validation** — the legacy release smoke suite passes with `1885 passed, 0 failed, 5 warnings` after the Developer recursion-budget merge; targeted Developer sandbox + recursion tests pass (`39 passed`).

### Release Notes & Risk Notes

- **Developer Studio is powerful by design** — coding tools can read, edit, run commands, and use Git inside the selected workspace according to the active approval mode. Users should connect only repositories they intend Thoth to inspect or modify.
- **Docker Sandbox is optional** — local execution remains available. Docker Sandbox requires Docker Desktop or a compatible Docker/Podman runtime, a local sandbox image, and enough disk space for shadow workspaces.
- **Custom Tools can execute repo-provided command logic** — Custom Tools are opt-in, testable, removable, and gated by normal tool enablement, but promoted tools should still be reviewed before broad chat availability.
- **Cloud embeddings send text to the chosen provider** — local embeddings remain available for users who want document/vector indexing to stay local.
- **Model catalog freshness is eventually consistent** — cached model rows make Settings faster and more stable, while manual/background refresh updates provider availability after the cache is built.
- **Workflow delivery changes may alter notification volume** — workflows tied to default delivery now follow the workflow-level default instead of sending everywhere.
- **Landing page has been updated for v3.21.0, not yet for v3.22.0 assets** — release download/version links should be updated after v3.22.0 artifacts are published.

### Files Changed

| File | Change |
|------|--------|
| `developer/`, `tools/developer_tool.py`, `tool_guides/developer_guide/`, `bundled_skills/developer_*` | Developer Studio workspace state, tools, approval policy, Git helpers, inspector snapshots, todos, diffs, Docker Sandbox, GitHub helpers, tool guide, and Developer skills |
| `developer/tool_capsules.py`, `tools/custom_tool_builder_tool.py`, `tool_guides/custom_tool_builder_guide/`, `plugins/loader.py`, `plugins/ui_settings.py` | Custom Tool creation, testing, promotion, plugin registration, settings/plugin UI integration, and global builder utility |
| `ui/home.py`, `ui/status_bar.py`, `ui/status_checks.py`, `ui/buddy.py`, `buddy/brain.py` | Home status-bar expansion, workflow console collapse/attention states, Buddy state cleanup, and desktop overlay focus behavior |
| `tasks.py`, `ui/task_dialog.py` | Workflow delivery defaults, per-workflow overrides, web-app run status delivery, and workflow dialog UI polish |
| `ui/chat.py`, `ui/chat_components.py`, `ui/streaming.py`, `ui/tool_trace.py`, `ui/timer_utils.py`, `agent.py` | Chat input model picker, Shift+Enter behavior, grouped tool traces, detached streaming recovery, inline approvals, safe timers, and Developer recursion budget |
| `ui/settings.py`, `ui/setup_wizard.py`, `ui/onboarding_center.py`, `ui/onboarding_state.py`, `ui/model_catalog.py`, `ui/command_center.py`, `ui/sidebar.py` | Settings reorganization/polish, onboarding overhaul, setup center, cached model catalog UI, and Developer/sidebar routing |
| `providers/ollama.py`, `providers/model_catalog.py`, `providers/model_catalog_cache.py`, `providers/transports/ollama_cloud.py`, `providers/runtime.py`, `providers/catalog.py` | Ollama Cloud support, improved Ollama/local/cloud catalog rows, background model catalog cache, and provider runtime wiring |
| `embedding_config.py`, `embedding_providers.py`, `documents.py`, `document_extraction.py`, `memory_extraction.py`, `knowledge_graph.py` | Configurable embedding providers, embedding metadata/stale-index checks, local/cloud embedding support, and memory release after heavy extraction |
| `channels/auth_store.py`, `channels/*.py`, `app.py` | Channel credential keyring migration, channel startup/status cleanup, startup sequencing, and shutdown cleanup |
| `stability.py`, `launcher.py`, `ui/head_html.py` | Crash reporting, client-side error capture, performance snapshots, event-loop lag logging, startup/shutdown diagnostics, and frontend error reporting |
| `installer/thoth_setup.iss`, `installer/build_linux_app.sh`, `.github/workflows/release.yml`, `scripts/check_linux_native_baseline.py`, `requirements.txt` | Packaging updates for channel auth, YouTube transcripts, embedding/document dependencies, and Linux native CPU-baseline guard |
| `tests/`, `tests/test_suite.py` | New focused regressions for Developer Studio, Docker Sandbox, Custom Tools, workflow delivery, onboarding, model catalog cache, embeddings, settings contracts, status checks, channel auth, chat traces, stability, and packaging |

---

## v3.21.0 — Buddy Companion, Model Picker Polish & Linux Startup Reliability

This release adds Thoth's **Buddy companion foundation**, a local-first animated presence that can live in the app sidebar, move around the workspace, and optionally open as a native desktop overlay. It also tightens Settings -> Models behavior, improves provider and Vision model selection, and hardens packaged startup on Windows and Linux so optional native dependency failures are easier to diagnose and less likely to block launch.

### Buddy Companion Foundation

- **Buddy subsystem** — adds a prompt-generated Buddy architecture with a thread-safe event bus, deterministic behavior brain, persistent config, pack validation, Hatch art/motion generation, canvas playback/effects, one dockable in-app Buddy, and a separate desktop overlay surface.
- **Live Thoth awareness** — Buddy receives chat streaming, thinking, tool, approval, workflow, notification, and voice-state events from existing runtime paths.
- **Single configured identity** — Buddy surfaces no longer render a separate companion name or duplicate Buddy-name setting; the assistant identity remains owned by Preferences, while Buddy UI focuses on state, personality, and motion.
- **Desktop overlay route** — adds `/buddy-overlay` plus pywebview helpers for a named Buddy window where native overlay support is available.

### Buddy Motion & UI Polish

- **Generated animation boundary** — Buddy ships with bundled first-party `glyph`, `lumen`, `ember`, `pixel`, `sprout`, and `orbit` motion packs. Hatch-generated custom Buddy art and compact image-to-video motion packs are copied into Thoth's served Buddy assets, while normal playback switches locally across idle, thinking, working, approval, success, and error states without runtime model calls.
- **Generated pack quality** — Hatch prompts request keyable backgrounds, frame padding, and rim-lit dark edges so generated packs preserve character detail during transparency compositing; Google Veo starts are paced during fresh bundled regenerations, and runtime corner-keying is gentler so bundled pack edges stay intact.
- **Motion semantics** — approval, denial, timeout, cancellation, interruption, and completion states now map to explicit Buddy clips; MP4 playback crossfades state changes, smooths loop restarts, and replays idle motion periodically without looking busy.
- **Dockable in-app presence** — Buddy starts inside a sidebar home circle, can be dragged into the workspace, leaves the sidebar dock visibly empty while away, snaps home when released near the dock, and returns home on app restart instead of persisting a stray position.
- **Settings polish** — Buddy Settings groups where Buddy appears, behavior, look, and generated-motion guidance in a dense Models-tab-style layout. Visual pack selection uses preview tiles, clears stale Hatch overrides when a bundled pack is selected, and refreshes existing in-app and desktop clients.
- **Hatch save recovery** — saving Buddy settings now preserves freshly generated Hatch art and motion pointers instead of falling back to the selected bundled pack. Hatch outputs are promoted into selectable user packs, still-only generated art remains valid when motion is poor or unavailable, generated packs can be switched back to still-only mode, generated Hatch packs can be deleted from the picker, motion retry regenerates the selected user-generated still without overwriting the selectable pack manifest, and new motion requests use provider-compatible 5-second clips. Full Buddy generation now runs as a background job with Home status-bar progress, completion notifications, and private baked-in still/video prompts so simple user concepts do not turn into pose sheets; the visible concept field stays clean while internal personality/style guidance remains private. Generated Hatch motion now preserves full-frame opaque stills and uses the same cover-framed corner-keying path as bundled motion packs, while transparent stills are composited onto a stable keyable background before video generation; existing Hatch packs whose manifest was overwritten by retry metadata are recovered when loaded, and stopping a workflow immediately moves Buddy out of the running-workflow state.

### Buddy Desktop Overlay Reliability

- **Native overlay stability** — desktop Buddy preserves important approval, denial, workflow, and error bubbles even in Quiet mode, keeps bubbles visible across rapid state settling, applies first-paint transparent document styling, and reveals only after the transparent Buddy document has painted.
- **Window creation fallback** — the native overlay retries with simpler pywebview options if a backend rejects transparency or hidden-window hints, avoids snapshot pushes into deleted NiceGUI clients, and guards startup health-check results so transient `None` values cannot crash the native window.
- **Workflow state cleanup** — approval denials and timeouts clear approval and workflow activity immediately; denied, timed-out, stopped, or cancelled workflow endings clear Buddy workflow-step state; successful multi-step workflow endings emit `done` instead of a misleading cancellation.

### Models, Vision & Settings Reliability

- **Settings and timer stability** — Settings -> Models opens the provider/model catalog lazily and caps provider rows so very large catalogs no longer crash the UI, while NiceGUI one-shot and polling timers clean up when clients disconnect or parent slots are deleted instead of flooding logs with deleted-slot errors.
- **Model catalog and picker clarity** — installed local Ollama chat models appear in Settings -> Models even when their family is not yet in Thoth's curated tool/vision capability lists. Brain and Vision pickers now make it clear that catalog rows must be pinned before they appear as everyday choices.
- **ChatGPT / Codex Vision pins** — Codex Vision pins keep their provider-specific image-input capability during Quick Choice refreshes, and the Codex Responses transport preserves multimodal image blocks so captured screenshots are sent to Codex Vision models instead of being flattened to text-only requests.
- **Vision and setting updates** — `thoth_update_setting` validates Brain and Vision model changes against Quick Choices, installed local Ollama models, and provider catalog rows before saving, exposes an explicit `vision_model` setting, and rejects invented or unavailable model names with actionable guidance.

### Linux & Startup Reliability

- **Linux launcher install-path fix** — the generated Linux launcher resolves installed symlink chains before computing the app root, so `~/.local/bin/thoth` starts the packaged app from `~/.local/share/thoth/current`; release CI smokes through the installed user launcher path.
- **Linux packaged startup resilience** — packaged Linux launches now report startup log tails, child-process exit details, configurable `THOTH_STARTUP_TIMEOUT`, and targeted hints for native OpenCV/FAISS/NumPy dependency failures. Camera and screenshot capture degrade gracefully if OpenCV/MSS cannot import instead of blocking app startup.
- **Linux native CPU-baseline compatibility** — packaged Python builds now keep NumPy below the newer Linux x86_64 wheel line that can require `x86-64-v2` CPU instructions, and Linux package builds scan embedded native libraries for `x86-64-v2/v3/v4` requirements before upload to prevent startup crashes on older x86_64 machines.
- **Linux installer UX hardening** — source-checkout builds support the root-level `bash build_linux_app.sh <version>` support command, install success messages print `~/.local/bin/thoth` when `~/.local/bin` is not on `PATH`, and maintainer docs distinguish unreleased tarball testing from the one-line installer that resolves published GitHub Release assets.
- **Optional native package diagnostics** — startup detects installed-but-broken optional native packages such as TorchCodec, logs a concrete recovery command, and makes Transformers treat broken TorchCodec as unavailable instead of letting optional audio/video helpers crash Thoth during startup.
- **Windows embedded-Python repair hardening** — Windows installer repair/upgrade replaces the bundled `{app}\python` runtime before copying the new payload, preventing manually installed or corrupted packages from surviving an over-the-top reinstall.

### Tests & Release Checks

- **Buddy coverage** — focused tests cover core event/config/asset behavior, Hatch motion activation, UTF-8 config loading, UI wiring, event source hooks, runtime fallback behavior, dockable in-app behavior, built-in motion semantics, and packaging inclusion. Manual-style browser smokes verify docked, undocked, and overlay playback from the bundled pack.
- **Reliability coverage** — startup hardening tests cover broken TorchCodec detection, Linux native dependency recovery hints, NumPy `x86-64-v2` startup failures, launcher log-tail diagnostics, Windows installer embedded-Python replacement, app import smoke, Settings -> Models catalog bounds and picker guidance, status-tool model validation, safe timer cleanup, and installed Linux launcher symlink/default invocation resolution.
- **Provider/Vision coverage** — provider tests cover ChatGPT / Codex Vision Quick Choice capability retention and Codex Responses multimodal image payload preservation.
- **Release smoke** — release and CI workflows build Windows, macOS, and Linux artifacts for v3.21.0, run focused startup/provider suites before installer builds, and smoke the installed Linux launcher path.
- **Test layout cleanup** — root-level test files now live under `tests/`, pytest discovers that folder by default, CI/release workflows call the moved paths, and installer regressions assert the `tests/` tree is not shipped in Windows, Linux, or macOS packages.
- **Current validation** — focused release tests pass (`110 passed, 2 skipped`), the legacy release smoke suite reports `ALL TESTS PASSED!`, full `pytest -q` passes (`255 passed, 3 skipped`), `git diff --check` is clean, stale-version search only finds the previous release's historical changelog section, and `docs/index.html` remains untouched.

### Release Notes & Risk Notes

- **Desktop overlay support varies by platform** — Buddy's in-app surface is the primary supported experience; the native transparent desktop overlay depends on pywebview/backend support and may fall back to simpler window options.
- **Generated Buddy assets are optional** — bundled motion packs run locally with no model call; Hatch-generated Buddy art/motion requires the configured image/video generation providers and their normal quotas/rate limits.
- **Linux native capture dependencies are optional** — missing OpenCV/MSS native libraries should not block startup, but camera and screenshot tools remain unavailable until the relevant platform packages are installed.
- **Landing page update deferred** — `docs/index.html` is intentionally not updated in this release-prep pass; download links and website version text will be updated separately after the v3.21.0 release assets are published.

### Files Changed

| File | Change |
|------|--------|
| `buddy/`, `static/buddy/`, `ui/buddy.py` | Buddy event/config/runtime surfaces, bundled motion packs, in-app docked/undocked UI, and desktop overlay route/runtime assets |
| `ui/settings.py`, `ui/model_catalog.py`, `providers/selection.py`, `providers/catalog.py`, `providers/codex.py`, `models.py` | Settings -> Models stability, picker clarity, Codex Vision capability retention, and provider/model catalog refinements |
| `providers/transports/codex_responses.py`, `vision.py`, `tools/thoth_status_tool.py` | Codex multimodal image payload preservation, startup-safe Vision capture backends, and controlled Brain/Vision setting updates |
| `launcher.py`, `startup_diagnostics.py`, `requirements.txt`, `installer/thoth_setup.iss`, `installer/install_deps.bat` | Startup diagnostics, Linux readiness failure context, Linux native CPU-baseline packaging guard, Windows embedded-Python repair, and optional native package recovery hints |
| `installer/build_linux_app.sh`, `installer/install-linux.sh`, `build_linux_app.sh`, `.github/workflows/release.yml`, `.github/workflows/ci.yml` | Linux launcher symlink resolution, root build wrapper, installed launcher smoke, and release/CI packaging checks |
| `docs/RELEASING.md`, `installer/README.md`, `README.md`, `docs/ARCHITECTURE.md` | Release checklist, installer, architecture, and user-facing Linux/provider/model guidance updates |
| `tests/`, `pytest.ini` | Focused startup/Linux/provider/model-selection regressions, release-smoke coverage, moved test discovery, and installer exclusion guards |

---

## v3.20.0 — Linux Support, MiniMax, Custom Setup, Linux & Ollama Reliability

This release extends the provider runtime work with **MiniMax** as a first-class API-key provider, a cleaner first-run path for custom OpenAI-compatible endpoints, real Linux packaging, and stronger local Ollama connection handling for Windows and custom host setups.

### 🐧 Linux Support

- **Self-contained Linux tarball** — releases now include `Thoth-X.Y.Z-Linux-x86_64.tar.gz`, built with python-build-standalone and the same source-copy contract as the macOS app bundle
- **One-line Linux install** — `installer/install-linux.sh` lets users install with a single `curl ... | bash` command while still verifying the release tarball SHA256 before running the bundled installer
- **XDG user install** — `install.sh` installs under `~/.local/share/thoth/releases/<version>`, updates `~/.local/share/thoth/current`, creates `~/.local/bin/thoth`, and installs a freedesktop desktop entry plus icon
- **Browser-first baseline** — Linux opens in the system browser by default and does not require pywebview, GTK/Qt, AppIndicator, or tray libraries to run
- **Optional native/tray modes** — `launcher.py --native` and `launcher.py --tray` remain available for Linux desktops with the relevant system libraries
- **Server mode** — `launcher.py --server --no-open --port <port>` supports headless Linux smoke and server-style launches
- **Linux updater path** — the updater can select Linux tarball assets, verify the SHA256 release manifest, install into the user-owned release tree, flip the `current` symlink, and restart through `~/.local/bin/thoth`
- **Headless keyring handling** — WSL and server Linux environments without Secret Service/KWallet now treat secure storage as unavailable without traceback spam; new secrets remain session-only rather than falling back to plaintext files

### 🧠 Providers & Setup

- **MiniMax provider support** — MiniMax M2 models can be connected as a first-class API-key provider through MiniMax's Anthropic-compatible endpoint, with catalog rows, provider labels, setup/settings key entry, `MINIMAX_API_KEY` support, and runtime routing through the existing Anthropic transport
- **Anthropic-compatible transport cleanup** — MiniMax now uses the same consolidated system-message handling required by Anthropic-style Messages APIs, avoiding failures from multiple non-consecutive system messages
- **MiniMax key validation** — credentials accepted by MiniMax but blocked by the documented insufficient-balance response are treated as valid credentials with a billing/account warning instead of as invalid keys
- **Custom/Self-hosted setup path** — first-run setup now supports Custom/Self-hosted OpenAI-compatible endpoints such as LM Studio alongside the normal Providers path for API-key users

### 🖥️ Ollama & Native Launcher Reliability

- **Ollama host parsing** — `OLLAMA_HOST` values with explicit ports and URL forms are parsed correctly for local daemon checks instead of assuming the default `11434` port
- **Ollama wildcard-host compatibility** — when `OLLAMA_HOST` is set to a bind wildcard such as `0.0.0.0` or `::`, Thoth now connects through a loopback client endpoint while preserving the configured port, so setup, model listing, downloads, local chat, vision, and dream-cycle busy checks do not incorrectly report Ollama as disconnected
- **Local vision model catalog restore** — Ollama and Custom/Self-hosted OpenAI-compatible catalogs now infer vision support for local model families such as Gemma 3, LLaVA variants, Moondream, MiniCPM-V, and Qwen-VL, so LM Studio and installed Ollama vision models appear in the Vision tab again
- **Free-port launcher startup** — the desktop launcher now verifies that a listener on `8080` is actually Thoth before reusing it; if another local service owns the port, Thoth starts on the next available local port instead of opening the foreign service
- **Session port source of truth** — the launcher passes the selected port through `THOTH_PORT`, and the NiceGUI app, main-app tunnel, SMS webhook registration, workflow webhook route, Settings tunnel toggle, and Designer published-link fallback all use that active app port
- **Launcher identity probe** — `/api/launcher-ping` lets the tray distinguish an existing Thoth instance from unrelated services while preserving direct `python app.py` launches on port `8080` by default
- **Linux-safe launcher modes** — the launcher now has explicit `--browser`, `--native`, `--tray`, `--no-tray`, `--server`, `--no-open`, `--port`, and `--host` flags; Windows and macOS keep their existing tray-first behavior while Linux defaults to browser/no-tray
- **Wayland clipboard fallback** — native-window clipboard access tries `wl-paste` before the existing `xclip` fallback on Linux

### 🧪 Tests & Release Checks

- **MiniMax provider coverage** — focused tests cover provider catalog wiring, runtime construction, key validation behavior, setup/settings surfaces, static model rows, and Anthropic-compatible message consolidation
- **Ollama endpoint regressions** — provider runtime tests cover `OLLAMA_HOST` variants including custom ports, URL forms, `0.0.0.0`, and IPv6 wildcard binds
- **Vision catalog regressions** — provider catalog tests cover installed/recommended Ollama vision rows plus LM Studio-style custom endpoint models with sparse OpenAI-compatible metadata
- **Launcher/app-port coverage** — app-port tests validate dynamic port selection, Thoth identity probing, and active-port propagation
- **Linux smoke coverage** — Ubuntu CI now launches the app and checks `/api/launcher-ping`; release CI builds the Linux tarball, unpacks it, runs the packaged launcher in server mode, and checks both `/api/launcher-ping` and the root UI page
- **Current validation** — focused Linux/app-port/secret-storage regression tests pass locally; full `test_suite.py` and `pytest -q` remain final release-gate checks before publishing artifacts

### ⚠️ Release Notes & Risk Notes

- **LM Studio custom endpoint smoke** — when testing LM Studio through the Custom/Self-hosted setup path, load the selected model with enough context for Thoth's agent prompt and enabled tool schemas. A `4096` context can fail with a misleading prompt-template error such as `No user query found in messages`; `32768` is a practical smoke-test baseline.

### 📁 Files Changed

| File | Change |
|------|--------|
| `models.py` | MiniMax static catalog rows, normalized Ollama endpoint handling, explicit Ollama client/base URL routing, local model listing/download/tool checks, and context lookup fixes |
| `providers/catalog.py`, `providers/auth_store.py`, `providers/runtime.py`, `providers/ollama.py` | MiniMax provider definition, `MINIMAX_API_KEY` mapping, Anthropic-compatible runtime routing, normalized Ollama runtime base URL construction, and local/custom vision catalog inference |
| `ui/setup_wizard.py`, `ui/settings.py` | MiniMax key entry plus Custom/Self-hosted setup and settings alignment |
| `vision.py`, `dream_cycle.py` | Local Ollama vision and busy-check calls now use the normalized client endpoint |
| `app_port.py`, `launcher.py`, `app.py` | Dynamic app-port selection, `THOTH_PORT` propagation, Thoth identity probing, and active-port NiceGUI startup |
| `installer/build_linux_app.sh`, `installer/install-linux.sh`, `.github/workflows/release.yml`, `.github/workflows/update-manifest.yml` | Linux tarball packaging, one-line installer bootstrap, release artifact upload, packaged smoke, and SHA256 manifest inclusion |
| `channels/sms.py`, `designer/publish.py`, `ui/settings.py` | Main-app tunnel, SMS webhook, Designer published-link, and Settings tunnel controls now follow the active app port |
| `test_provider_*.py`, `test_app_port.py`, `test_linux_support.py`, `test_suite.py` | MiniMax, custom setup, Ollama endpoint, Linux packaging/updater/launcher, and app-port regression coverage |

---

## v3.19.0 — Provider Runtime Foundation & ChatGPT / Codex

Thoth's model layer has been rebuilt around a first-class **provider runtime**. API-key providers, local Ollama models, custom OpenAI-compatible endpoints, media providers, and ChatGPT / Codex subscription access now flow through one provider-aware catalog and picker system instead of a mix of legacy cloud lists, starred models, and per-screen dropdown logic.

This release also adds **ChatGPT / Codex** as a distinct subscription-backed provider. It is intentionally separate from OpenAI API-key access: Codex uses an in-app ChatGPT sign-in, keeps Thoth-owned tokens in the OS credential store, and labels duplicate model names as `OpenAI API` versus `ChatGPT / Codex` so users always know which route they are using.

### 🧠 Provider Runtime Foundation

- **New `providers/` subsystem** — provider definitions, metadata-only config, keyring-backed provider secrets, catalog normalization, runtime construction, status summaries, error normalization, Quick Choices, custom endpoint support, and routing-profile foundations now live in one dedicated package
- **Provider runtime facade** — OpenAI, OpenRouter, Anthropic, Google AI, xAI, custom OpenAI-compatible endpoints, Ollama catalog rows, and ChatGPT / Codex all route through a shared runtime layer while preserving the public `models.py` compatibility API
- **Stable model refs** — provider-backed picker values use refs such as `model:openai:gpt-5.5` and `model:codex:gpt-5.5`, keeping identical raw model IDs distinct across providers
- **Provider-aware labels** — duplicate model names now show route labels such as `GPT-5.5 — OpenAI API` and `GPT-5.5 — ChatGPT / Codex` in chat, Designer, workflow, status, and settings pickers
- **Metadata-only provider config** — `providers.json` stores provider state, Quick Choices, catalog cache, fingerprints, and status metadata; raw API keys and OAuth tokens stay in the OS credential store when available
- **Status and insight awareness** — Thoth Status now exposes provider-aware model/runtime context and an `insights` category, while Dream Cycle Phase 5 includes model/provider/media context in its system snapshot before generating actionable insights
- **Custom endpoint foundation** — custom OpenAI-compatible endpoints can be saved, refreshed, and surfaced as provider catalog rows without overloading the built-in OpenAI provider

### ⚙️ Settings → Providers & Settings → Models

- **Providers tab cleanup** — the old Cloud surface is now **Providers**. It focuses on provider connection state, API keys, ChatGPT / Codex sign-in, health, refresh, setup guidance, and custom endpoint management
- **Models tab ownership** — model browsing, raw provider catalogs, local Ollama catalog rows, pin/unpin actions, defaults, and Quick Choices now live in **Settings → Models**
- **Consolidated Model Catalog** — a category-first catalog groups Brain, Vision, Image, and Video-capable rows by provider, with inline actions for pinning, setting defaults, downloading local models, and clearing disabled reasons
- **Polished Defaults panel** — Brain, Vision, Image, and Video defaults use compact provider/local badges, context controls, enable switches, and empty states that point users to the catalog instead of scattering model controls across tabs
- **First-run setup alignment** — setup now offers migration before model setup, supports the Providers path for API-key users, and points users to Settings → Models for exact model pinning after launch

### 💬 Picker Unification

- **One picker source** — chat header overrides, live chat model override, background workflow model override, Designer inline model selection, Telegram `/model`, and Thoth Status model updates all use the same provider-aware Quick Choice helpers
- **Surface-specific choices** — Brain, Vision, Image, and Video surfaces filter models by capability so media-only models do not leak into normal chat and chat-only models do not appear as image/video options
- **Legacy compatibility** — existing starred cloud models and bare model IDs are migrated or resolved without breaking saved settings, while new provider-backed selections preserve their provider route
- **Runtime banner cleanup** — chat status now uses dynamic provider display labels, so custom providers and ChatGPT / Codex show accurate route names instead of hardcoded cloud labels

### 🔐 ChatGPT / Codex Subscription Provider

- **In-app ChatGPT sign-in** — direct Codex runtime requires Thoth's device-flow ChatGPT sign-in and stores Thoth-owned OAuth tokens in the OS credential store
- **CLI auth boundary** — external Codex CLI auth files are display-safe metadata/reference hints only. Thoth can show that a CLI login exists, but it does not copy runnable tokens from `~/.codex/auth.json`
- **Live Codex catalog** — ChatGPT / Codex catalog discovery uses `https://chatgpt.com/backend-api/codex/models?client_version=1.0.0` when OAuth runtime credentials are present, caches display-safe metadata, filters hidden/internal rows, and falls back to documented subscription models when live discovery is unavailable
- **Responses transport** — `ChatCodexResponses` handles the ChatGPT/Codex Responses SSE backend, bearer/account headers, streaming text, function-call chunks, tool-call replay, and 401 refresh retry behavior
- **Tool-call parity** — Codex streaming now emits LangChain tool-call chunks, so normal chat can execute tools instead of ending with empty assistant messages when Codex asks for workspace/tool context
- **Current-turn fallback** — checkpoint fallback only uses an AI answer from the current submitted turn, preventing stale prior assistant text from being replayed after an empty streaming turn

### 🖼️ Media Providers & Model Catalog

- **Image/video model routing** — image generation and video generation models participate in provider-aware selection, catalog pinning, and surface filtering
- **Provider media status** — Thoth Status and Models settings can report media provider availability and selected image/video models without treating media rows as Brain models
- **Ollama catalog parity** — downloadable Ollama rows appear as non-runnable catalog entries until installed, with local download actions in the Models catalog
- **Vision reuse** — provider models with image capability can be detected and reused by the Vision feature alongside local vision models

### 🎨 Designer & Streaming Reliability

- **Detached stream cleanup** — long Designer/browser sessions now clear terminal active-generation bookkeeping when the graph finishes, even if the browser client disconnects during streaming
- **Final-response hydration** — detached completions reload active thread messages from LangGraph checkpoints before rebuilding the UI, so final assistant prose appears after reconnect instead of being hidden behind stale in-memory state
- **Stored HTML normalization** — Designer project HTML no longer persists render-time `data:image/...base64` payloads; stored projects keep canonical `asset://...` references while preview/export resolves assets at render time
- **Preview timer cleanup** — Designer preview polling timers deactivate on client disconnect or deleted-parent errors instead of continuing to touch removed NiceGUI clients
- **Stale-run recovery** — sending a new Designer/chat message can drop stale terminal generation entries while still blocking truly live runs

### 💻 Claude Code Delegation Skill

- **New bundled skill** — `bundled_skills/claude_code_delegation/SKILL.md` teaches Thoth how to coordinate Claude Code CLI as an external coding worker for implementation, review, refactor, and larger repository tasks
- **Thoth remains coordinator** — the skill keeps Thoth responsible for scoping the request, checking local state, choosing the narrowest Claude Code tool permissions, inspecting diffs, running verification, and explaining results to the user
- **Approval-gated shell workflow** — Claude Code runs through Thoth's shell workflow with explicit working-directory checks, bounded print-mode commands, `--allowedTools`, `--max-turns`, optional budget limits, and no permission bypass unless the user explicitly asks
- **Secret and safety boundaries** — the skill warns not to forward API keys, Thoth memory, private notes, or sensitive user data to Claude Code unless explicitly requested, and it forbids destructive git, deploy, production migration, and secret-handling delegation without clear user approval
- **Interactive mode guidance** — print mode is preferred; interactive/tmux-style Claude Code orchestration is documented as advanced and best suited to macOS/Linux/WSL2 with explicit cleanup

### 🧪 Tests & Release Checks

- **Focused provider suites** — new provider tests cover config normalization/masking, keyring namespace storage and chunking, provider catalog inference, model selection refs, media model filtering, custom endpoints, runtime construction, and ChatGPT / Codex OAuth/catalog/transport behavior
- **Bundled skill coverage** — the main suite validates `claude_code_delegation` as a bundled skill and checks the skill parser/discovery path that loads it
- **Designer regressions** — `test_suite.py` covers detached finalization cleanup, stale terminal generation recovery, deleted-client detach detection, Designer asset canonicalization, preview timer cleanup, and checkpoint hydration for detached final answers
- **Release smoke** — `test_suite.py` validates v3.19.0 version consistency across `version.py`, Windows installer, macOS app plist, CI release workflow, bug report template, and install dependencies
- **Packaging smoke** — Windows installer coverage includes recursive `providers/` plus `ui/model_catalog.py` and `ui/provider_settings.py`; macOS app packaging includes `providers` and the full `ui` package
- **Clean first-run smoke** — a temporary `THOTH_DATA_DIR` import/config check confirms setup wizard and provider config load cleanly before any provider state exists
- **Final validation** — direct `test_suite.py` passes with the release-smoke checks, and full `pytest -q` passes with `159 passed, 1 skipped`

### ⚠️ Release Notes & Risk Notes

- **Codex runtime sign-in** — ChatGPT / Codex models only run after an in-app ChatGPT sign-in stores Thoth-owned OAuth tokens in the local OS credential store
- **Subscription backend risk** — ChatGPT / Codex uses ChatGPT's subscription/internal Codex backend rather than the public OpenAI API. The endpoint, catalog shape, auth requirements, rate limits, and model availability may change upstream without the same stability guarantees as the public API
- **Privacy** — when a ChatGPT / Codex model is selected, the current conversation plus model-visible tool context and tool results are sent to ChatGPT / Codex for that turn. Durable Thoth data such as memories, documents, files, and other conversations stay local unless explicitly included in the active conversation or exposed through a tool result
- **Manual smoke still required** — before publishing installers, run clean-machine Windows/macOS smoke for first launch, Settings → Providers, Settings → Models catalog/pinning/defaults, ChatGPT / Codex sign-in/status, shared model pickers, and a long Designer/browser task with reconnect

### 📁 Files Changed

| File | Change |
|------|--------|
| **`providers/`** | **New** — provider definitions, config, auth store, catalog normalization, runtime facade, status summaries, Quick Choices, custom endpoints, media helpers, Ollama catalog integration, Codex OAuth/catalog/runtime support, and transport adapters |
| **`providers/transports/codex_responses.py`** | **New** — ChatGPT / Codex Responses transport with SSE streaming, tool-call chunks, tool-call replay, and auth-refresh retry support |
| **`ui/provider_settings.py`** | **New** — Settings → Providers connection, credential, ChatGPT sign-in, health, refresh, setup, and custom endpoint UI |
| **`ui/model_catalog.py`** | **New** — consolidated Settings → Models catalog UI for provider/local rows, pinning, defaults, downloads, and surface filtering |
| `models.py` | Provider-aware model refs, runtime/provider/context resolution, Quick Choice compatibility, legacy selection handling, and local/provider facade updates |
| `ui/settings.py` | Providers/Models split, polished model defaults panel, catalog embedding, media defaults, and provider-aware picker wiring |
| `ui/chat.py`, `ui/chat_components.py`, `ui/task_dialog.py` | Shared provider-aware model picker options and dynamic provider labels for chat, Designer, and workflow/background overrides |
| `channels/telegram.py` | `/model` command uses provider Quick Choices instead of legacy starred cloud models |
| `tools/image_gen_tool.py`, `tools/video_gen_tool.py`, `tools/thoth_status_tool.py` | Media model provider selection, image/video status reporting, and model-setting updates through shared provider selection helpers |
| `tool_guides/thoth_status_guide/SKILL.md`, `bundled_skills/self_reflection/SKILL.md`, `dream_cycle.py`, `insights.py` | Status guide, self-reflection, and Dream Cycle insight snapshot alignment with provider runtime, media defaults, and active insight status |
| `agent.py` | Current-turn-only checkpoint fallback for empty streaming turns so stale prior answers are not replayed |
| `bundled_skills/claude_code_delegation/SKILL.md` | **New** — approval-gated Claude Code CLI delegation workflow for coding, review, and refactor tasks |
| `designer/editor.py`, `designer/preview.py`, `ui/streaming.py` | Designer asset canonicalization, deleted-client detection, detached completion hydration, active-generation cleanup, and preview timer disconnect handling |
| `ui/setup_wizard.py` | Provider path copy and Quick Choice seeding aligned with Settings → Models ownership |
| `installer/thoth_setup.iss`, `installer/build_mac_app.sh`, `installer/README.md` | Provider runtime/UI packaging, v3.19.0 installer docs, clean first-run and Codex credential-boundary notes |
| `README.md`, `docs/ARCHITECTURE.md`, `docs/RELEASING.md`, `docs/index.html` | User-facing provider/Codex docs, architecture notes, release checklist updates, and v3.19.0 download/version references |
| `test_provider_*.py`, `test_thoth_status_media.py`, `test_suite.py`, `pytest.ini`, `scripts/dummy_openai_endpoint.py` | Focused provider/media/runtime/Codex tests, release smoke checks, pytest ignore config, and local OpenAI-compatible dummy endpoint for manual custom-provider testing |

---

## v3.18.0 — External MCP Tools, Migration Wizard & Secure API Keys

Thoth now has a full **Model Context Protocol client** for connecting external MCP servers as native dynamic tools without letting a broken server take down the app. This release also adds a guarded **Hermes/OpenClaw migration wizard** in Preferences, moves normal core and plugin API-key saves into the OS credential store, and fixes a cloud-model default regression where a saved GPT/Claude/Gemini/Grok/OpenRouter model could be replaced by a local Ollama fallback when the cloud-model cache was empty.

The MCP runtime supports stdio, Streamable HTTP, and SSE transports; handles tool, resource, and prompt surfaces; classifies destructive tools; routes risky actions through Thoth's existing interrupt approvals; and keeps all external server config isolated in `mcp_servers.json`. Marketplace search can pull from curated starters plus MCP directories, while dependency handling covers common user-space runtimes such as Node.js, uv, and Playwright Chromium, leaving heavier requirements like Docker as clear manual setup tasks.

### 🔌 MCP Client & Dynamic Tools

- **New `mcp_client/` subsystem** — persistent config, runtime sessions, result normalization, safety classification, marketplace discovery, dependency checks, and structured diagnostics live under a dedicated package instead of being mixed into built-in tool code
- **Native parent tool** — new `tools/mcp_tool.py` registers **External MCP Tools** as the parent toggle; actual MCP server tools are injected dynamically through `as_langchain_tools()` after discovery
- **Namespaced tool wrappers** — MCP tools are exposed as `mcp_<server>_<tool>` so external tool names cannot collide with native tools or each other
- **Transport support** — stdio, Streamable HTTP, and SSE servers are supported through the Python MCP SDK, with per-server connect timeout, tool timeout, output cap, environment, headers, working directory, and command/URL settings
- **Resources and prompts** — MCP resources and prompts can be exposed as optional utility tools per server, separately from the server's normal tool list
- **Model-facing output normalization** — text, structured content, embedded resources, links, image/binary blocks, errors, empty responses, and oversized outputs are normalized before they reach the LLM

### 🛡️ Safety, Permissions & Fault Isolation

- **Global kill switch** — disabling MCP stops active sessions, clears the runtime catalog, removes dynamic MCP tools from the agent, and keeps the saved server configuration for later re-enable
- **Per-server and per-tool toggles** — users can enable the MCP client globally, then choose exactly which servers and tools are active
- **Destructive-tool gates** — tools whose names, descriptions, or MCP annotations indicate write/send/delete/run/deploy/payment-style behavior require approval; destructive tools are not auto-enabled after discovery
- **Native capability overlap labels** — servers that overlap built-in Thoth memory, browser, filesystem/document, web search, channel, or Designer capabilities are labeled and require manual tool selection
- **Untrusted external output handling** — MCP guide instructions tell the agent to treat MCP results as untrusted external content and prefer native Thoth tools for Thoth-owned capabilities
- **Startup-safe design** — missing SDKs, bad JSON config, missing commands, failed child processes, broken endpoints, and server connection failures degrade to status rows and logs instead of blocking Thoth startup
- **Shutdown cleanup** — app shutdown now closes MCP child sessions so external stdio processes are not left behind

### 🧭 Settings UI, Import & Marketplace Search

- **Settings → MCP tab** — add/edit/import/test/refresh/delete MCP servers from the GUI with the same simple enable-checkbox pattern as built-in tools
- **Tool review surface** — after a successful test, discovered tools show descriptions, input schema summaries, destructive/approval badges, enable checkboxes, and approval toggles for non-destructive tools
- **Import disabled by default** — JSON imports and marketplace entries are saved disabled until tested and reviewed
- **Curated starter catalog** — recommended entries cover common external MCP use cases while preserving risk, trust, overlap, and requirement metadata
- **Directory search** — marketplace search can use official registry-style sources plus PulseMCP, Smithery, and Glama adapters with cache/curated fallback when live sources are unavailable or irrelevant
- **Diagnostics dialog** — masked config plus live runtime status are available from the MCP settings surface for troubleshooting without exposing secrets

### 🔄 Hermes & OpenClaw Migration Wizard

- **Preferences-launched wizard** — Settings → Preferences now exposes an **Open Migration Wizard** action instead of a permanent top-level migration tab, keeping this one-time setup flow out of the main settings sidebar
- **Supported sources** — detects and plans imports from Hermes Agent (`.hermes`) and OpenClaw (`.openclaw`, legacy `.clawdbot` / `.moltbot`) with provider-mismatch guards so the wrong source type does not produce a misleading partial plan
- **Preview-first flow** — scan builds a dry-run plan only; apply requires explicit review and writes only the currently selected items
- **Mapped data** — imports identity/persona files, memory files, daily OpenClaw memory, skills, model/provider settings, disabled MCP server definitions, and opt-in API keys/tokens
- **Manual-review boundaries** — channels, approvals, browser, cron, hooks, tools, broad runtime state, and unknown/risky source data stay skipped or archive-only instead of being activated live
- **Backups and reports** — existing targets are backed up before replacement, repeated writes to the same target preserve the original once per run, and every apply writes `plan.json`, `result.json`, `backup_manifest.json`, and `summary.md`
- **Secret redaction** — migration reports redact secret-shaped values and archive snapshots redact JSON/key-value files; API key import remains an explicit opt-in
- **MCP safety** — migrated MCP server definitions stay disabled until reviewed, so a bad imported server cannot break startup or automatically expose risky external tools

### 🔐 API Key Secure Storage

- **OS credential store** — saved core and plugin API keys now use the platform keyring through `keyring` instead of normal plaintext JSON storage
- **Metadata-only file** — `~/.thoth/api_keys.json` stores saved-state, keyring service, timestamps, and masked fingerprints, not raw API key values
- **Plugin secret parity** — plugin-declared API keys use the same keyring-backed path with metadata-only `plugin_secrets.json` state
- **Legacy migration** — existing plaintext `api_keys.json` files are imported into the keyring on load; if the OS keyring is unavailable, Thoth keeps legacy keys readable with a warning instead of crashing startup
- **No silent plaintext fallback** — new saves during keyring failure become session-only rather than creating new plaintext API-key files
- **Safer Settings UI** — saved keys are not prefilled into password fields; blank inputs leave existing keys unchanged and clear actions are explicit
- **Migration integration** — selected Hermes/OpenClaw API keys route through target-profile secure storage and migration reports remain redacted

### 🧠 Cloud Model Defaults

- **Cache-empty provider inference** — GPT, Claude, Gemini, Grok, and slash-style OpenRouter model IDs are recognized as cloud models even before the provider cache has been refreshed
- **Default preservation** — `refresh_cloud_models()` no longer rewrites a saved cloud default to a local Ollama fallback simply because keys, network access, or provider discovery are temporarily unavailable
- **Regression coverage** — `test_suite.py` now checks provider inference, cache-empty cloud detection, and preservation of saved cloud defaults such as `gpt-5.5`

### ⚙️ Runtime Requirements

- **Requirement detection** — stdio servers infer required launchers from commands such as `npx`, `uvx`, and `docker`, plus Playwright browser requirements for Playwright MCP
- **Managed easy installs** — Thoth can install private user-space Node.js LTS, uv, and Playwright Chromium runtimes under `~/.thoth/runtimes/` without packaging those runtimes inside Thoth
- **Manual complex installs** — non-trivial system dependencies such as Docker are surfaced with setup guidance instead of being bundled or silently installed
- **Managed environment injection** — resolved runtime paths are added only to the MCP child process environment, avoiding global PATH mutation

### 🧠 Agent, Status & Guide Integration

- **Tool display names** — dynamic MCP calls render with readable labels such as `MCP: microsoft_docs_search (microsoft-learn-mcp)` in tool-call UI
- **Browser-loop controls** — MCP browser tools participate in Thoth's browser snapshot trimming and loop-control logic so long browsing runs do not flood context
- **Background workflow safety** — destructive MCP tools respect the workflow safety mode: approval-required modes interrupt, while explicit allow-all mode can run enabled destructive MCP tools
- **Thoth Status integration** — `thoth_update_setting` can enable/disable the global MCP client through the normal tool-toggle path, keeping the parent registry tool and runtime state synchronized
- **New MCP tool guide** — `tool_guides/mcp_guide/SKILL.md` documents when to use external MCP tools, how to treat MCP output, how to handle MCP errors, and how global disable behaves

### 🧪 Tests & Release Checks

- **Focused offline suite** — new `test_mcp_client.py` covers bad config fallback, secret masking, destructive detection, marketplace fallback/filtering, conflict policy, runtime requirement inference, managed runtime env injection, settings rows, stdio discovery/call, tool enable/approval toggles, global MCP disable, bad server failure, display names, background safety, and MCP browser loop controls
- **Opt-in live suite** — new `test_mcp_real_world_e2e.py` plus `scripts/mcp_real_world_e2e.py` validate real public MCP servers outside normal CI, including Microsoft Learn and Context7
- **Main regression coverage** — `test_suite.py` includes MCP modules in import/consistency checks and validates the focused MCP test files are part of the tracked suite
- **Migration regression suite** — new `test_migration_core.py`, `test_migration_detection.py`, `test_migration_planner.py`, `test_migration_apply.py`, and `test_migration_wizard_ui.py` cover source detection, wrong-provider guards, dry-run planning, conflict behavior, backup/report generation, redaction, daily memory import, UI helper behavior, and Preferences placement
- **API key storage suite** — new `test_api_key_storage.py` covers keyring-backed writes, metadata-only files, legacy plaintext migration, keyring-unavailable fallback, session-only new saves, and delete behavior

### 📁 Files Changed

| File | Change |
|------|--------|
| **`mcp_client/`** | **New** — isolated MCP client package for config, runtime sessions, marketplace search, requirement handling, safety classification, logging, conflicts, result normalization, and curated starters |
| **`tools/mcp_tool.py`** | **New** — parent External MCP Tools registry entry that injects dynamic MCP LangChain tools |
| **`ui/mcp_settings.py`** | **New** — Settings → MCP tab with add/import/browse/test/refresh/delete flows, requirement install buttons, diagnostics, and per-tool enable/approval controls |
| **`tool_guides/mcp_guide/SKILL.md`** | **New** — agent guidance for safe use of external MCP tools and global MCP disable semantics |
| **`test_mcp_client.py`** | **New** — offline MCP regression suite focused on robustness and failure isolation |
| **`test_mcp_real_world_e2e.py`** | **New** — opt-in unittest wrapper for live public MCP checks |
| **`scripts/mcp_real_world_e2e.py`** | **New** — maintainer release check for real MCP endpoints and dynamic wrapper invocation |
| **`migration/`** | **New** — pure models, redaction, source detection, realistic fixtures, dry-run planners, and guarded apply/report engine for Hermes/OpenClaw migrations |
| **`ui/migration_wizard.py`** | **New** — Preferences-launched scan/review/apply wizard with category summaries, selection controls, conflict handling, and report path display |
| **`test_migration_*.py`** | **New** — focused migration coverage for models, detection, planners, apply/report behavior, and UI helpers |
| **`secret_store.py`** | **New** — small platform-keyring wrapper with data-directory-scoped service names and testable backend hooks |
| **`test_api_key_storage.py`** | **New** — focused API key storage regression suite for keyring, legacy migration, metadata redaction, and fallback behavior |
| `agent.py` | Treats MCP tool output as untrusted, resolves readable MCP tool labels, and applies browser-loop handling to MCP browser tools |
| `app.py` | Starts MCP discovery non-fatally during startup and closes MCP sessions during shutdown |
| `api_keys.py` | Moves normal saved API keys to secure keyring storage, keeps compatibility helpers, migrates legacy plaintext, and supports migration imports into target data directories |
| `plugins/state.py` | Moves plugin-declared API-key secrets to the same keyring-backed storage model with metadata-only local state and session-only fallback for new saves when keyring is unavailable |
| `plugins/ui_plugin_dialog.py` | Stops prefilling saved plugin secrets, shows configured state, and adds explicit clear controls |
| `models.py` | Infers common cloud model providers without relying on a populated cache and preserves saved cloud defaults during refresh failures/cache misses |
| `ui/settings.py` | Adds the Preferences migration launcher while preserving old `Migration` deep-link routing to Preferences; key inputs now show masked saved-state instead of prefilled secrets |
| `tools/thoth_status_tool.py` | Synchronizes the `mcp` tool toggle with the global MCP client switch |
| `tool_guides/thoth_status_guide/SKILL.md` | Documents MCP global toggle behavior through Thoth Status |
| `test_suite.py` | Adds model-default regression checks for cloud provider inference and refresh preservation |
| `requirements.txt` | Adds the Python MCP SDK, LangChain MCP adapter dependencies, and `keyring` |
| `installer/thoth_setup.iss` | Bundles the new MCP client package, MCP settings UI, MCP parent tool, guide, migration package/UI, and secure secret-store helper |

## v3.17.0 — Designer Studio II: Interactive Modes, Video Gen & Review Flow

Designer graduates from a single-mode deck authoring tool into a full multi-mode design studio. Five project modes now ship — **deck**, **document**, **landing page**, **app mockup**, and **storyboard** — each with its own canvas rules, prompt guardrails, and curated template gallery. Interactive modes (landing / app_mockup / storyboard) run on a new sandboxed **runtime bridge** that turns declarative `data-row-bot-action` attributes into real in-preview navigation, state toggles, and media playback without letting the agent write free-form `<script>`. A new **video generation tool** joins image generation as a first-class asset producer. A surgical tool surface — move, duplicate, restyle, refine-text, add-chart, insert-component, critique-page, apply-repairs — lets the agent edit pages without rewriting HTML. A new **review dialog** and **mutation diff** show exactly what changed turn over turn. The agent is bound by mode-specific **content budgets** and a **post-critique repair loop** so pages no longer clip at the canvas edge. Editable PPTX export is rewritten around isolated-page rasters so overlapping text no longer bleeds between slides. Designer assets now live under a **shared `utils/`** layer, and the home UI picks up bulk-select, skeleton loading, confirm dialogs, and richer sidebar + status bar states. Outside Designer, Thoth ships its own **in-app auto-updater** — packaged Windows and macOS builds now check GitHub Releases in the background, surface an `⬆ vX.Y.Z` pill in the status bar, and install SHA256- and code-signature-verified updates without leaving the app.

### 🎨 Designer — Five Modes & Interactive Runtime

Designer is no longer deck-only. Each mode has dedicated canvas semantics, prompt guidance, template gallery, and preview behaviour.

- **Five project modes** — `deck`, `document`, `landing`, `app_mockup`, `storyboard` with mode-aware canvas rules (fixed-slide vs. scrollable vs. device viewport) and mode-aware prompt injection
- **Interactive runtime bridge** — new `designer/runtime/` ships a sandboxed JS + CSS bridge loaded into preview, export, and published output; the agent uses declarative `data-row-bot-action="navigate:…"`, `toggle_state:…`, and `play_media:…` attributes instead of `<script>` tags or `on*` handlers
- **Multi-route / multi-screen projects** — `designer/page_navigator.py`, `designer/route_graph.py`, and `designer/interaction.py` let landing, app_mockup, and storyboard projects chain screens with real transitions (`fade`, `slide_left`, `slide_up`) and state-scoped overlays
- **Hotspot recorder** — new `designer/hotspot_recorder.py` turns a click on any preview element into a wired navigate or toggle action without hand-editing HTML
- **Command palette** — new `designer/command_palette.py` gives keyboard-driven access to every designer tool
- **Zero-state quick-starts** — new `designer/zero_state.py` shows per-mode starter chips when a project is empty; the first-draft CTA and quick-start panel now dismiss themselves as soon as the user commits
- **Template gallery overhaul** — `designer/template_gallery.py` and `designer/templates.py` add curated starters for every mode (pitch deck, brief, landing hero, three-route app scaffold, four-shot storyboard, SaaS dashboard, and more), upload-as-template, brand preset selection, and attached-file persistence through the setup flow

### 🖼️ Media, Image Placement & Video Generation

Designer media becomes more structured and more correct — agent-generated images land in the right containers, and video is a first-class asset type.

- **Typed image slots + 5-path resolver** — `designer/ai_content.py` now fills images through (1) `data-row-bot-image-slot` / `data-row-bot-shot-visual` typed slots, (2) `position="replace:SELECTOR"` targeting, (3) heuristic empty-placeholder detection covering hero/product/photo/recipe/screen/phone/card visuals, (4) blank `<img>` replacement, and (5) an overlay fallback as a last resort
- **Correct cover sizing** — when a wrapped image fragment drops into a slot, `object-fit:cover` is applied to the actual `<img>`/`<video>` element instead of an outer `<div>` where the property has no effect; stale width/height/margin from authored placeholders is stripped
- **Video generation tool** — new `tools/video_gen_tool.py` plus `tool_guides/video_guide/` give Thoth a first-class video-generation surface with provider routing and documented guidance
- **Editable PPTX raster isolation** — `designer/export.py` opens a fresh Playwright page per slide raster, captures `src`/`objectFit`/`objectPosition` for `<img>` and `svgOuterHTML` for inline `<svg>`, and renders at `device_scale_factor=2` so structured PPTX exports match the preview without text bleeding between slides
- **Shared media helpers** — new `utils/media.py` and `utils/text.py` centralise asset normalisation used by Designer, export, and channels

### 🧠 Agent Authoring Guardrails & Critique Loop

Mode-specific content budgets and a mandatory repair loop stop the agent from shipping clipped, overlapping, or cramped pages.

- **Content budgets per mode** — `designer/prompt.py` now enforces explicit per-page limits: document (130–160 words, ≥32–48 px bottom padding), deck (≤5 bullets, heading ≤4.5rem, 64–96 px edges), storyboard (one eyebrow + heading + paragraph + ≤2 metadata cards + direction + footer strip), landing (responsive sections with real padding), app_mockup (fixed device viewport with status/tab chrome)
- **Authoring rules** — explicit guidance forbids decorative CSS art stacked on top of heading text, requires horizontal button rows with distinct ghost/outline secondaries, and mandates typed image slots over absolute-positioned overlays
- **Post-critique repair loop** — after major rewrites the agent must call `designer_critique_page` and then either `designer_apply_repairs(["overflow"])` or split content to an additional page via `designer_add_page`; no mode ships a clipped page
- **Expanded overflow detection** — `designer/critique.py` now flags card-heavy pages (≥7 card-like `<div>`s) in addition to section-heavy pages, catching storyboards and dashboards the old heuristic missed
- **Brand lint** — new `designer/brand_lint.py` catches hardcoded colours and fonts before they leave the tool
- **Mutation diff + review dialog** — new `designer/mutation_diff.py`, `designer/review.py`, and `designer/review_dialog.py` let the user inspect exactly what the agent changed, page by page, turn over turn

### 🧰 New Designer Tooling

The agent gets a surgical tool surface so it can make targeted edits instead of rewriting full-page HTML.

- **Critique + repair** — `designer_critique_page` reports hierarchy / overflow / contrast / readability / spacing findings; `designer_apply_repairs` applies deterministic fixes for selected categories
- **Curated blocks** — `designer_insert_component` inserts hero callouts, stats bands, testimonials, pricing cards, and timeline steps from a shared component library
- **Surgical element edits** — `designer_move_image`, `designer_replace_image`, `designer_move_element`, `designer_duplicate_element`, `designer_restyle_element`, and `designer_refine_text` preserve existing layout and assets
- **Interactive mode tools** — `designer_add_screen`, `designer_link_screens`, `designer_set_interaction`, `designer_preview_screen`, `designer_reorder_routes`, and `designer_set_mode` drive multi-route editing through the runtime bridge
- **Share, publish, resize** — `designer_publish_link`, `designer_resize_project`, `designer_share_link`, and QR helpers in new `designer/qr_utils.py` round out the share-and-ship path

### 💬 UI & Workflow Updates

The home surface and chat stack pick up quality-of-life improvements shared by Designer and the main chat.

- **Bulk select + confirm dialogs** — new `ui/bulk_select.py` and `ui/confirm.py` give every list-based surface batch actions with a consistent confirm flow
- **Skeleton loading** — new `ui/skeleton.py` renders placeholder blocks while Designer gallery cards, threads, and published links hydrate
- **Timer utilities** — new `ui/timer_utils.py` standardises polling and debounce patterns used across the home tab and designer editor
- **Sidebar + command center** — `ui/sidebar.py` adds richer thread controls, batch operations, and pinned-thread affordances; `ui/command_center.py` tightens the insights panel
- **Chat + streaming refresh** — `ui/chat.py`, `ui/streaming.py`, and `ui/render.py` polish the streaming message area, attachment handling, and tool-call rendering
- **Home tab stability** — `ui/home.py` now polls for the chat container mount before dispatching an initial build so first-draft messages no longer race the UI

### 🛰️ Channels

All four messaging adapters pick up attachment and stability fixes introduced alongside the video generation tool.

- **Shared media capture** — new `channels/media_capture.py` centralises image/audio/document handling reused by Discord, Slack, Telegram, and WhatsApp
- **Discord** — voice-warning suppression and richer attachment flows in `channels/discord_channel.py`
- **Slack / Telegram / WhatsApp** — consistent media attachment, streaming-edit, and link-preview handling across `channels/slack.py`, `channels/telegram.py`, `channels/whatsapp.py`, and the WhatsApp `channels/whatsapp_bridge/bridge.js`

### 🔧 Tools & Status

- **Video generation tool** — new `tools/video_gen_tool.py` with matching `tool_guides/video_guide/`
- **Thoth Status** — `tools/thoth_status_tool.py` adds double-gated model normalisation, video-generation status, and syncs with the updated tool guide in `tool_guides/thoth_status_guide/SKILL.md`
- **Browser tool** — `tools/browser_tool.py` stability fixes
- **X tool** — `tools/x_tool.py` adds OAuth rate-limit-aware health checks
- **Registry** — `tools/__init__.py` and `tools/registry.py` register the video tool alongside existing surfaces

### 🐛 Bug Fixes

- **First-draft CTA persistence** — the "Build First Draft" button and quick-start panel now delete themselves as soon as the user clicks, instead of lingering over the chat thread
- **First-draft references** — attached files are persisted as project references before the first turn so their extracted content reaches the agent on the initial build
- **Upload handler** — Designer file upload switches to `e.file.read()` with an async/sync dual path, fixing `AttributeError: UploadEventArguments.name` and `NoneType context manager` crashes on the first upload
- **Initial chat container race** — `ui/home.py` polls up to 5 s for the chat container to mount before sending the initial build message instead of silently dropping it
- **PPTX text duplication** — editable PPTX exports no longer overlay overlapping text between slides; each raster is rendered in an isolated Playwright page
- **Image overlay fallback** — agent-generated images land in the correct container via typed slots and heuristic placeholder detection instead of floating as absolute overlays on top of existing content
- **Slot sizing** — inner `<img>` elements get proper `width:100%;height:100%;object-fit:cover` styles; previously `object-fit` was applied to a wrapper `<div>` where it had no effect

### ⬆ In-App Auto-Updates

Thoth now ships its own background updater so users on packaged Windows / macOS builds get new releases without ever leaving the app.

- **Background scheduler** — new stdlib-only `updater.py` polls the GitHub Releases API on a daemon thread (30-second startup delay, every 6 hours, 24-hour debounce). Checking is on by default; if there's no Internet the call fails silently and the next tick retries. Dev installs (running from a `.git/` checkout) are detected and the scheduler is skipped
- **Status-bar pill** — `ui/status_bar.py` renders an `⬆ vX.Y.Z` chip when a newer release is available; the pill subscribes to updater state-change notifications and clears itself when the user installs or skips
- **What's-New dialog** — new `ui/update_dialog.py` shows the release notes, an **Install now** primary action, and **Skip this version** / **Remind me later** secondary actions; skipped versions and dismissed banners persist to `~/.thoth/update_config.json`
- **Settings surface** — Settings → Preferences → Updates exposes channel selection (stable / beta), the skip list with one-click un-skip, a manual **Check now** button, and the last-checked / last-success timestamps
- **SHA256-verified downloads** — every release body embeds a `<!-- row-bot-update-manifest -->` fenced block (`schema: 1`, per-asset sha256). The updater downloads the platform-specific asset, computes its hash, and refuses to launch the installer on mismatch
- **OS code-signature gate** — Windows runs `signtool.exe verify /pa` (Authenticode); macOS runs `codesign --verify --deep --strict`. A failed signature check aborts the install before the OS installer is launched
- **Per-platform asset routing** — Windows expects `ThothSetup_X.Y.Z.exe`, macOS expects `Thoth-X.Y.Z-macOS-{arm64|x86_64}.dmg`; arch detection picks the right Mac asset automatically
- **Hand-off** — Windows launches the Inno Setup installer in silent mode (`/SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS`) so it can swap files in place and re-launch Thoth; macOS opens the verified DMG
- **Agent surface** — new `tools/updater_tool.py` registers `thoth_check_for_updates` (read-only) and `thoth_install_update` (interrupt-gated). The dynamic self-knowledge block surfaces "Update available: …" when applicable, and `thoth_status` adds an `updates` category
- **Release plumbing** — new `scripts/append_sha_manifest.py` computes and patches the manifest block into a published GitHub release body; new `.github/workflows/update-manifest.yml` runs it automatically on `release: [published, edited]`; new `.github/workflows/notarize-submit.yml` and `.github/workflows/notarize-check.yml` handle Apple notarization with stapling

### 🧰 Other Changes

- **Shared utilities** — new top-level `utils/` package with `media.py` and `text.py` consolidates helpers previously duplicated across Designer, channels, and export
- **Designer storage & history** — `designer/storage.py` and `designer/history.py` tighten snapshot handling and Windows-safe atomic writes
- **Prompt scaffolding** — `prompts.py`, `self_knowledge.py`, and `memory.py` feed richer identity, self-knowledge, and threads context into the agent
- **Installer packaging** — `installer/thoth_setup.iss` bumps to v3.17.0 and bundles the new Designer runtime assets and video-guide skills
- **Skills & guides** — `bundled_skills/design_creator/SKILL.md` and `tool_guides/designer_guide/SKILL.md` are rewritten around the five modes, typed image slots, and the critique-repair loop

### 🧪 Tests

- **Regression expansion** — `test_suite.py` picks up **~2,700 new lines** of coverage, heavily focused on Designer modes, runtime bridge, export isolation, image slot resolution, critique thresholds, and the video generation tool
- **Section 73: Auto-Update** — 16 dedicated tests covering the updater public API, config persistence, manifest parsing and SHA256 verification, per-platform asset selection, channel filtering and skip-list handling, state transitions, dev-install detection, and `thoth_check_for_updates` / `thoth_install_update` tool registration

### 📁 Files Changed

| File | Change |
|------|--------|
| **`designer/runtime/`** | **New** — sandboxed JS + CSS runtime bridge loaded into preview, export, and published output |
| **`designer/brand_lint.py`** | **New** — catches hardcoded colours / fonts before they leave the tool |
| **`designer/command_palette.py`** | **New** — keyboard-driven access to every designer tool |
| **`designer/hotspot_recorder.py`** | **New** — click-to-wire navigate / toggle actions in preview |
| **`designer/mutation_diff.py`** | **New** — turn-over-turn diff of agent-authored page changes |
| **`designer/qr_utils.py`** | **New** — QR helpers for shareable published links |
| **`designer/review.py`** | **New** — review model + state for inspecting agent mutations |
| **`designer/review_dialog.py`** | **New** — UI surface for the review flow |
| **`designer/route_graph.py`** | **New** — multi-route graph model for interactive modes |
| **`designer/zero_state.py`** | **New** — per-mode quick-start chip suggestions |
| **`tools/video_gen_tool.py`** | **New** — first-class video generation tool |
| **`tool_guides/video_guide/`** | **New** — tool-usage guide for video generation |
| **`utils/`** | **New** — shared `media.py` / `text.py` helpers used by Designer, export, and channels |
| **`ui/bulk_select.py`** | **New** — batch-select primitive shared across home surfaces |
| **`ui/confirm.py`** | **New** — standard confirm-dialog helper |
| **`ui/skeleton.py`** | **New** — skeleton loading blocks for galleries and lists |
| **`ui/timer_utils.py`** | **New** — polling / debounce utilities |
| `designer/ai_content.py` | 5-path image slot resolver, `object-fit:cover` applied to the real media element, stripped stale author styles |
| `designer/editor.py` | First-draft CTA + quick-start panel self-dismiss; reference-aware send path; richer chat wiring |
| `designer/export.py` | Isolated-page raster per slide for editable PPTX; captures `objectFit` / `objectPosition` / `svgOuterHTML` |
| `designer/templates.py` | Curated starters for every mode (pitch, brief, landing hero, three-route app, four-shot storyboard, SaaS dashboard, more) |
| `designer/template_gallery.py` | Five-mode gallery, upload-as-template, brand preset selector, attached-file persistence |
| `designer/tool.py` | Adds critique / repair / insert-component / move / duplicate / restyle / refine-text / video-gen / interactive-mode tools |
| `designer/prompt.py` | Mode-specific canvas rules and content budgets, authoring guardrails, post-critique repair loop |
| `designer/critique.py` | Overflow detection now also flags card-heavy pages |
| `designer/page_navigator.py` | Interactive-mode route switching and preview wiring |
| `designer/preview.py` | Multi-route interactive rendering, runtime bridge injection |
| `designer/state.py` | Five-mode project model and interactive-mode metadata |
| `designer/storage.py` | Tighter atomic writes and history handling |
| `designer/interaction.py` | Declarative data-attribute action model |
| `designer/presentation.py` | Presenter-mode support for storyboard and multi-route projects |
| `designer/publish.py` · `designer/share_dialog.py` | Published-link + QR share flow |
| `designer/setup_flow.py` · `designer/briefing.py` · `designer/session.py` · `designer/home_tab.py` · `designer/history.py` · `designer/render_assets.py` · `designer/html_ops.py` | Five-mode setup, briefing, session, home-tab, history, asset hydration, and HTML-ops refinements |
| `channels/media_capture.py` | **New** — shared channel media helper |
| `channels/discord_channel.py` · `channels/slack.py` · `channels/telegram.py` · `channels/whatsapp.py` · `channels/whatsapp_bridge/bridge.js` | Media capture, voice-warning suppression, and attachment fixes |
| `ui/home.py` | Initial-build chat container polling; designer tab refinements |
| `ui/sidebar.py` · `ui/command_center.py` · `ui/chat.py` · `ui/streaming.py` · `ui/render.py` · `ui/settings.py` · `ui/status_bar.py` · `ui/head_html.py` · `ui/helpers.py` · `ui/export.py` · `ui/state.py` | Sidebar batch actions, skeleton/confirm plumbing, chat streaming polish, settings and status bar updates |
| `tools/__init__.py` · `tools/registry.py` | Registers the video generation tool |
| `tools/browser_tool.py` · `tools/x_tool.py` | Browser stability + X OAuth rate-limit health check |
| `tool_guides/designer_guide/SKILL.md` · `tool_guides/thoth_status_guide/SKILL.md` | Rewritten for five modes, typed slots, critique-repair loop, and video generation |
| `bundled_skills/design_creator/SKILL.md` | Updated authoring behaviour for the five modes |
| `agent.py` · `app.py` · `dream_cycle.py` · `memory.py` · `tasks.py` · `threads.py` · `self_knowledge.py` | Agent / app / dream-cycle / memory / tasks / threads / self-knowledge refinements |
| `installer/thoth_setup.iss` | v3.17.0 packaging with bundled runtime and video guide; bundles `updater.py`, `ui/update_dialog.py`, `tools/updater_tool.py`, and `scripts/append_sha_manifest.py`; `CloseApplications=yes` / `RestartApplications=yes` for in-place auto-update swap |
| **`updater.py`** | **New** — stdlib-only background update scheduler with channel selection, manifest verification, and OS code-signature gating |
| **`ui/update_dialog.py`** | **New** — What's-New dialog with Install / Skip / Remind-me-later flow |
| **`tools/updater_tool.py`** | **New** — agent-surface tools `thoth_check_for_updates` and `thoth_install_update` |
| **`scripts/append_sha_manifest.py`** | **New** — computes SHA256 of release assets and patches the `<!-- row-bot-update-manifest -->` block into the GitHub release body |
| **`.github/workflows/update-manifest.yml`** | **New** — runs `append_sha_manifest.py` automatically on `release: [published, edited]` |
| **`.github/workflows/notarize-submit.yml`** · **`.github/workflows/notarize-check.yml`** | **New** — Apple notarization submit + poll + staple workflow |
| `.github/workflows/release.yml` | Builds Windows installer + signed macOS DMG/PKG; Authenticode signing block staged for Certum cert |
| `app.py` | Calls `start_update_scheduler()` at boot |
| `tools/thoth_status_tool.py` | Adds `updates` status category alongside double-gated model normalisation and video-generation status |
| `self_knowledge.py` | Dynamic self-knowledge block surfaces "Update available: …" when the updater has detected one |
| `docs/ARCHITECTURE.md` | Updated for the new Designer runtime, utilities layout, and Auto-Updates subsystem |
| `README.md` | Adds the **⬆ Auto-Updates** section |
| `test_suite.py` | ~2,700 lines of new Designer / runtime / export / image-slot / critique / video-tool coverage; **Section 73** adds 16 auto-update tests |

## v3.16.0 — Designer Studio, Self-Aware Status & Insight Engine

Thoth gains a full **Designer Studio** for building multi-page presentations, one-pagers, marketing material, and reports inside the app. Designer ships with a home-screen gallery, unified setup flow, live editor, brand controls, reusable components, AI image generation, chart embedding, presenter mode, published deck links, and export to **PDF / HTML / PNG / PPTX**. Outside Designer, Thoth becomes more **self-aware** — a new **Thoth Status** tool can inspect live configuration, tools, channels, logs, and Designer state, **identity** is now configurable, and the dream cycle now produces actionable **insights** surfaced in the Workflow Console. The home UI gains a dedicated **Designer** tab, a new **status bar** with configurable avatar and live health pills, and extracted shared chat components used by both the main chat and Designer. Ships with major regression expansion, including dedicated coverage for Designer Studio, identity, self-knowledge, Thoth Status, and insights, bringing the suite to **1751 PASS / 0 FAIL / 4 WARN**.

### 🎨 Designer Studio

A complete in-app design subsystem for decks, one-pagers, reports, and marketing layouts.

- **New `designer/` subsystem** — gallery, setup flow, editor, preview, export, publish, presentation, history, references, storage, AI content, and brand modules across ~35 new files
- **Home-screen Designer tab** — `ui/home.py` adds a first-class Designer surface alongside Workflows, Knowledge, and Activity, with a project gallery and direct launch into the editor
- **Unified project setup flow** — template selection, aspect ratio / canvas sizing, project brief capture, and create-only vs create-and-build-first-draft flows are handled in one entry point instead of separate dialogs
- **Live multi-page editor** — page navigator, canvas resize controls, interactive preview editing, in-place text editing, undo/redo, and snapshot history support iterative design work without leaving the app
- **Brand system** — brand presets, color/font controls, logo placement, and brand-variable injection allow consistent styling across pages and exports
- **Reusable design blocks** — curated components, critique helpers, and deterministic repair flows support structured layout building and safe cleanup passes
- **AI-assisted content tools** — generate images, refine copy, add charts, generate notes, and update individual pages without rewriting whole projects
- **Presentation and sharing** — presenter mode, separate audience window support, publishable deck links, and export to PDF / HTML / PNG / PPTX complete the end-to-end workflow

### 🖼️ Asset-Backed Design Media

Designer media now uses persisted asset references instead of bloating project HTML with inline image payloads.

- **Canonical asset refs** — stored project HTML now uses `asset://<asset-id>` references for generated images, inserted images, replaced images, and charts
- **Persistent media storage** — Designer assets are stored on disk per project and hydrated for preview, export, publish, and presentation output when needed
- **Compatibility normalization** — render and load paths tolerate legacy data URIs, legacy `asset:` schemes, and malformed “asset-like” identifiers instead of failing hard or leaving broken placeholders
- **Compact project state** — `designer_get_project` and stored page HTML stay small and structured because binary image data no longer rides inside every page update
- **Windows-safe atomic writes** — project and asset persistence now use unique temp files plus replace retries for common Windows file-lock cases, avoiding temp-file races and placeholder-only failures

### 🪞 Self-Aware Status & Identity

Thoth can now inspect and describe its own state more accurately, and selected self-management actions are exposed through a dedicated tool.

- **New `thoth_status` tool** — query version, model, channels, memory, skills, tools, API keys, tasks, voice, image generation, video generation, config, logs, errors, and Designer project state from one place
- **Controlled self-management** — `thoth_update_setting` can change selected settings such as model, context caps, dream-cycle settings, tool toggles, skill toggles, image-generation model, video-generation model, and self-improvement mode with explicit approval
- **Identity module** — new `identity.py` persists assistant name and personality in user config, sanitizes prompt-injection-like text, and stores the self-improvement toggle
- **Dynamic prompt identity** — `prompts.py` now builds the agent system prompt from the configured identity instead of relying solely on the static fallback string
- **Self-improvement hooks** — Thoth Status can create new user skills and patch existing skills with backups and bundled-skill overrides when self-improvement is enabled
- **New tool guide** — `tool_guides/thoth_status_guide/SKILL.md` documents when to query status, when to inspect logs, and how controlled setting changes should be handled

### 🧠 Self-Knowledge, Memory & Insights

The agent now has a richer internal model of its own capabilities, and the dream cycle can turn system observations into actionable follow-up.

- **Self-knowledge manifest** — new `self_knowledge.py` defines a structured feature manifest, dynamic state block, and identity line so the agent can answer “what can you do?” more consistently
- **Designer and self-awareness prompting** — prompt scaffolding now includes self-knowledge and a dedicated `DREAM_INSIGHTS_PROMPT` for turning recent system activity into structured insight objects
- **Insights engine** — new `insights.py` persists, deduplicates, prunes, pins, dismisses, and applies insights across categories including error patterns, skill proposals, tool configuration, knowledge quality, usage patterns, and system health
- **Workflow Console integration** — `ui/command_center.py` adds an Insights panel with dismiss, pin, investigate, and apply actions, including one-click application of auto-fixable skill proposals
- **Richer memory / graph metadata** — memory extraction and knowledge-graph flows now support aliases, source metadata, stronger relation handling, and updated self-knowledge integration

### 💬 UI & Workflow Updates

- **Shared chat primitives** — new `ui/chat_components.py` extracts the chat message area, upload flow, and input bar into reusable components shared by the main chat and Designer
- **Status bar overhaul** — `ui/status_bar.py` replaces the old home logo section with a configurable avatar, cached health pills, and a diagnosis button wired into `ui/status_checks.py`
- **Dynamic health checks** — status checks now cover model availability, cloud APIs, channels, tunnel state, scheduler status, memory extraction freshness, and OAuth-backed tools with consistent `CheckResult` handling
- **Settings wiring** — settings now expose identity configuration and related persistence instead of treating the assistant name/personality as static
- **Design workflow guidance** — new bundled `design_creator` skill plus the Designer tool guide help steer presentation and layout workflows more consistently

### 🐛 Bug Fixes

- **Designer image placeholders** — preview and editor rendering now correctly hydrate persisted Designer image assets instead of leaving placeholder-only image blocks when stored HTML contains non-canonical asset references
- **Gallery preview accuracy** — Designer gallery cards load the real current first-page content instead of relying on stale summary HTML
- **Atomic save collisions on Windows** — overlapping project saves no longer collide on a shared temp path; unique temp files and replace retries handle common `WinError 2`, `WinError 5`, and `WinError 32` cases more safely
- **Graceful legacy asset handling** — malformed legacy base64 payloads, invalid legacy logo data, and unresolved legacy asset refs degrade safely instead of breaking the whole project render path

### 🔧 Other Changes

- **Tool registration** — `tools/__init__.py` now registers both the new Thoth Status tool and the Designer tool on startup
- **Local presentation assets** — `static/reveal/` and `static/fonts/` add self-hosted presentation/runtime assets for Designer export and presentation flows
- **Version single source of truth** — new `version.py` centralizes the app version string for reuse across the app and tools
- **Installer / packaging updates** — installer and requirements changes pull the new Designer and self-awareness surfaces into the packaged app

### 🧪 Tests

- **Dedicated Designer coverage** — `test_suite.py` adds Section 72 for Designer Studio, covering imports, setup flow, component rendering, storage, prompt building, preview, export, tool registration, and asset-backed media behavior
- **Self-awareness coverage** — new tests cover `identity.py`, `self_knowledge.py`, `tools/thoth_status_tool.py`, and `insights.py`, including prompt injection sanitization, status categories, insight CRUD, and semantic deduplication
- **Designer E2E plan** — `docs/DESIGNER_E2E_TEST.md` documents the manual end-to-end validation path for gallery, editor, branding, AI content, export, and presenter mode
- **Regression expansion** — the combined suite now validates the new Designer, self-awareness, and insights surfaces end to end, reaching **1751 PASS / 0 FAIL / 4 WARN**

### 📁 Files Changed

| File | Change |
|------|--------|
| **`designer/`** | **New** — full Designer subsystem: gallery, setup, editor, preview, export, publish, presentation, history, references, storage, assets, and AI content |
| **`tools/thoth_status_tool.py`** | **New** — self-introspection and controlled self-management tool |
| **`identity.py`** | **New** — persistent assistant name / personality configuration with sanitization |
| **`self_knowledge.py`** | **New** — feature manifest, identity line, and self-knowledge prompt block |
| **`insights.py`** | **New** — persisted dream-cycle insights engine with dedup / apply flows |
| **`ui/chat_components.py`** | **New** — shared chat UI components for main chat and Designer |
| **`bundled_skills/design_creator/SKILL.md`** | **New** — behavior skill for structured design workflows |
| **`tool_guides/designer_guide/SKILL.md`** | **New** — tool-usage guide for Designer workflows |
| **`tool_guides/thoth_status_guide/SKILL.md`** | **New** — tool-usage guide for self-status and self-management |
| `app.py` | Launches the dedicated Designer editor flow and published-deck setup |
| `dream_cycle.py` | Insight generation and refinement updates |
| `knowledge_graph.py` | Richer metadata, relation handling, and graph-side refinements |
| `memory_extraction.py` | Updated extraction flow and self-knowledge integration |
| `prompts.py` | Dynamic identity prompt construction and dream insights prompt |
| `skills.py` | Self-improvement and guide-related skill plumbing |
| `tools/__init__.py` | Registers `thoth_status` and the Designer tool |
| `ui/home.py` | Adds the Designer tab, gallery launch, and editor entry flow |
| `ui/command_center.py` | Adds the Insights panel and insight actions |
| `ui/settings.py` | Identity and related settings persistence wiring |
| `ui/status_bar.py` | Replaces the old logo area with avatar + health status UI |
| `ui/status_checks.py` | Expanded health checks for channels, tunnel, model, OAuth, and memory extraction |
| `requirements.txt` | Dependency updates for the new Designer and self-awareness surfaces |
| `test_suite.py` | Dedicated Designer and self-awareness regression coverage |
| `docs/DESIGNER_E2E_TEST.md` | **New** — manual Designer end-to-end test plan |

## v3.15.0 — Multi-Channel Messaging, X Tool, Tunnels & Tool Guides

Thoth goes **multi-channel** — four new messaging adapters join Telegram: **WhatsApp** (via Baileys bridge with QR pairing), **Discord**, **Slack**, and **SMS** (Twilio). All five channels share full parity: streaming responses, typing indicators, reactions, media capture, slash commands, and thread management. A new **tunnel manager** (ngrok) auto-exposes webhook ports so channels like SMS receive inbound messages without manual port forwarding. The **X (Twitter) tool** adds native read, post, and engagement capabilities via OAuth 2.0 PKCE. A **tool guides** system auto-injects per-tool usage instructions into the system prompt when tools are enabled, replacing 120+ lines of hardcoded prompt text. The **sidebar** gains a live **channel health monitor** with status dots, icons, and last-activity tracking. A **chat input redesign** wraps the composer in a modern card layout. Generated images now **persist to disk** so channels can send them after generation. Ships with **~76 net new tests** across 3 sections, covering the X tool, finish-reason detection, and tunnel infrastructure.

### 📡 Multi-Channel Messaging

Four new channel adapters give Thoth the same conversational experience across five platforms.

- **WhatsApp** — Node.js bridge powered by Baileys v6 with QR code pairing (displayed in Settings); inbound/outbound text, photos, documents, and voice; YouTube URL extraction with rich link previews via oEmbed + thumbnail fetch; Markdown-to-WhatsApp formatting with table conversion; streaming responses via rate-limited message edits; typing indicators and emoji reactions
- **Discord** — `discord.py` adapter with DM-based messaging; OAuth bot token authentication with numeric User ID gating; streaming via message edits; reactions, typing, slash commands, and media support
- **Slack** — `slack-bolt` adapter with Socket Mode for zero-webhook operation; DM threading; streaming responses via `chat.update`; reactions, typing, and file uploads
- **SMS** — Twilio adapter with inbound webhook receiver; outbound via Twilio REST API; MMS photo support; requires tunnel for inbound delivery
- **Channel parity** — all 5 channels share media capture helpers (`channels/media_capture.py`), auth utilities (`channels/auth.py`), slash command handling (`channels/commands.py`), corrupt-thread detection (`channels/thread_repair.py`), approval routing (`channels/approval.py`), and YouTube URL extraction (`channels/__init__.py`)
- **Auto-start** — each channel has an `auto_start` config flag; `app.py` imports all five adapters at startup and starts configured channels automatically
- **Channel tool factory** — `channels/tool_factory.py` delegates target resolution to each channel's `get_default_target()` method, replacing hardcoded Telegram-only logic; running channels auto-inject their send/photo/document tools into the agent graph

### 🔗 Tunnel Manager

A provider-agnostic tunnel infrastructure for exposing local webhook ports to the internet.

- **`tunnel.py`** — `TunnelProvider` ABC with `NgrokProvider` implementation using `pyngrok`; thread-safe `TunnelManager` singleton
- **Auto-lifecycle** — channels call `tunnel_manager.start_tunnel(port)` on start and `stop_tunnel(port)` on shutdown; orphaned ngrok processes killed at app startup via `kill_stale_ngrok()`
- **Settings UI** — Tunnel Settings section in the Channels tab with provider picker (ngrok), auth token input, active tunnel display, and optional main-app tunnel toggle
- **Health check** — `check_tunnel()` in `status_checks.py` reports active tunnel count and URLs

### 🐦 X (Twitter) Tool

Native X API v2 integration with OAuth 2.0 PKCE authentication — no external CLI or tweepy dependency.

- **13 tools** — `x_get_timeline`, `x_get_user_tweets`, `x_search`, `x_get_tweet`, `x_post_tweet`, `x_reply`, `x_retweet`, `x_like`, `x_unlike`, `x_get_mentions`, `x_get_followers`, `x_get_following`, `x_get_user`
- **OAuth 2.0 PKCE flow** — browser-based authorization with local HTTP callback server; token persistence and auto-refresh; tier detection (Free/Basic/Pro) with endpoint gating
- **Rate limiting** — per-endpoint rate limit tracking with automatic backoff and retry
- **Settings UI** — Accounts tab with X (Twitter) panel showing connection status, API key configuration with step-by-step setup guide, and Connect/Disconnect buttons

### 📘 Tool Guides

A new skill category that auto-injects per-tool usage instructions into the system prompt.

- **`tool_guides/` directory** — 13 SKILL.md files (browser, calendar, chart, email, filesystem, math, shell, telegram, tracker, vision, weather, wiki, x) containing focused tool-usage instructions
- **`tools` field in SKILL.md** — skills can now declare linked tools; when any linked tool is enabled, the guide auto-activates without manual toggling
- **Prompt cleanup** — 120+ lines of hardcoded tool instructions removed from `AGENT_SYSTEM_PROMPT` in `prompts.py`; replaced by dynamically-injected tool guides that only appear when relevant tools are enabled
- **UI separation** — `get_manual_skills()` returns only user-created skills for the Settings Skills tab; tool guides are hidden from manual toggle but always active when their tools are on
- **Skill editor** — new "Linked Tools" multi-select field with chip display for creating tool-linked skills

### 📊 Sidebar Channel Monitor

A live channel health panel in the sidebar, replacing the status bar channel pills.

- **Channel monitor panel** — renders below the conversation list with status dots (green = running, amber = stopped, grey = not configured), channel-specific icons, display names, and relative last-activity times ("2m ago", "1h ago")
- **Activity tracker** — `channels/base.py` tracks `record_activity()` / `get_last_activity()` per channel; all 5 channel handlers call `record_activity()` on each inbound message
- **5-second polling** — `ui.timer(5.0)` refreshes the panel; click any row to open Settings
- **Status bar cleanup** — channel pills filtered from `_render_pills()` in `ui/status_bar.py`; channel health checks remain in the diagnosis dialog

### 💬 Chat Input Redesign

The chat composer is modernized with a card-based layout.

- **Rounded card** — input wrapped in a styled column with `border-radius: 18px`, subtle border, and translucent background
- **File chips inside card** — attached file chips render inside the input card instead of a separate row above
- **Auto-scroll fix** — `wheel`/`touchstart` timestamp tracking prevents the MutationObserver feedback loop on Mac WKWebView that caused auto-scroll to fight user scrolling

### 🖥️ Native App Improvements

- **External link handling** — links in chat now open in the system browser instead of navigating in-app; in pywebview mode, routes through `JsApi.open_url()` via `window.pywebview.api`
- **Context menu paste fix** — right-click Paste now correctly focuses the target element before inserting text; fallback to `document.execCommand('paste')` on clipboard API failure
- **Viewport lock** — `html, body { overflow: hidden }` prevents page-level scrolling in the native window
- **Layout padding** — bottom padding added to prevent chat input from touching the window edge

### 🖼️ Image Persistence to Disk

Generated and edited images now persist to the per-thread media directory.

- **`_save_image_to_disk()`** — saves base64 image data to `~/.thoth/media/{thread_id}/gen_NNN.png` (or `edit_NNN.png`) using the existing media pipeline from `threads.py`
- **All providers** — OpenAI, xAI, and Google image gen/edit paths now call `_save_image_to_disk()` after generation; the saved path is included in the tool result so channels can reference it for sending photos
- **Received files** — `channels/media.py` gains `copy_to_workspace()` to copy inbound attachments into the filesystem-tool workspace (`Received Files/`) with dedup

### ⚡ Streaming on Telegram

Telegram responses now stream live instead of waiting for the full answer.

- **Placeholder + edit pattern** — sends a "⏳" placeholder message, then progressively edits it with accumulated tokens and tool status lines
- **Rate-limited edits** — `_tg_edit_consumer()` edits at most every 1.5 seconds to respect Telegram API rate limits; uses a `queue.Queue` bridge between the sync agent executor and the async Telegram event loop
- **Overflow protection** — if the accumulated text exceeds `MAX_TG_MESSAGE_LEN`, streaming stops editing and the final response is sent as a fresh split message

### ⚠️ Finish-Reason Detection

- **`_finish_reason` tracking** — `_stream_graph()` now reads `response_metadata.finish_reason` from each streaming chunk
- **Truncation warning** — when `finish_reason == "length"`, appends a user-visible warning: "⚠️ This response was cut short by the model's output token limit"

### 🐛 Bug Fixes

- **YouTube Shorts URLs** — `youtube.com/shorts/` pattern added to all 3 Python regexes (`channels/__init__.py`, `ui/render.py`, `ui/constants.py`) and the bridge; previously Shorts links were silently dropped
- **Thread ordering** — WhatsApp and Discord `_get_or_create_thread` now always call `_save_thread_meta`, not just for new threads; conversations correctly reorder by last message in the sidebar
- **Channel thread icons** — WhatsApp (📲 / `forum`), Discord (🎮 / `sports_esports`), and SMS (`textsms`) threads show correct icons in the sidebar
- **Sidebar thread limit** — `SIDEBAR_MAX_THREADS` bumped from 8 to 10
- **OAuth token message** — "re-authenticate in Settings → Google" corrected to "Settings → Accounts"
- **Search tools filter** — Settings → Search & Knowledge now uses an allowlist (`web_search`, `duckduckgo`, `wolfram_alpha`, `arxiv`, `wikipedia`, `youtube`) instead of a blocklist, preventing new tools from being silently hidden

### 🔧 Other Changes

- **Settings → Accounts tab** — Google Account panel refactored into `_build_google_account_panel()` with live status text; new X (Twitter) panel with OAuth flow and tier detection
- **Settings → Channels tab** — dynamic `_build_channel_panel(ch)` renders auto-generated config UI for any registered channel using `config_fields`; tunnel settings section
- **Channel `webhook_port` / `needs_tunnel`** — new properties on `Channel` ABC for channels that need inbound webhooks
- **Channel `get_default_target()`** — new method on `Channel` ABC; replaces hardcoded Telegram-only target resolution in tool factory
- **`check_channels()` returns list** — `run_all_checks()` and `run_light_checks()` now handle list-returning check functions via `isinstance(result, list)` flattening
- **Deleted `tools/telegram_tool.py`** — 244 lines removed; Telegram send/photo/document tools now generated dynamically by the channel tool factory
- **Requirements** — 5 new dependencies (`slack-bolt`, `twilio`, `discord.py`, `pyngrok`, `qrcode`)

### 🧪 Tests

- **~76 net new tests** across 3 new sections (65–67), updating and expanding existing sections
- **Section 65: X (Twitter) Tool** — OAuth token management, API tier detection, tool registration, rate limiting, Settings Accounts tab with X section
- **Section 66: Streaming Finish-Reason Detection** — `_finish_reason` tracking in `_stream_graph`, truncation warning injection, `response_metadata` parsing
- **Section 67: Tunnel & Webhook Infrastructure** — `tunnel.py` module structure, `TunnelManager` singleton, ngrok provider, Settings tunnel section, channel `needs_tunnel` / `webhook_port` properties
- **Existing section updates** — removed obsolete Telegram-specific prompt tests (TELEGRAM MESSAGING, EMAIL ATTACHMENTS sections moved to tool guides); updated approval channel tests

### 📁 Files Changed

| File | Change |
|------|--------|
| **`tunnel.py`** | **New** — Tunnel manager with ngrok provider |
| **`tools/x_tool.py`** | **New** — X (Twitter) tool with 13 API endpoints and OAuth 2.0 PKCE |
| **`channels/whatsapp.py`** | **New** — WhatsApp channel adapter (Baileys bridge) |
| **`channels/discord_channel.py`** | **New** — Discord channel adapter |
| **`channels/slack.py`** | **New** — Slack channel adapter (Socket Mode) |
| **`channels/sms.py`** | **New** — SMS/Twilio channel adapter |
| **`channels/auth.py`** | **New** — Shared channel auth utilities |
| **`channels/commands.py`** | **New** — Shared slash command handling |
| **`channels/approval.py`** | **New** — Approval routing for channels |
| **`channels/media_capture.py`** | **New** — Media capture helpers |
| **`channels/thread_repair.py`** | **New** — Corrupt-thread detection |
| **`channels/whatsapp_bridge/`** | **New** — Node.js bridge (bridge.js, package.json) |
| **`tool_guides/`** | **New** — 13 tool guide SKILL.md files |
| `channels/__init__.py` | YouTube URL extraction + Shorts regex |
| `channels/base.py` | Activity tracker, `webhook_port`, `needs_tunnel`, `get_default_target()` |
| `channels/media.py` | `copy_to_workspace()` for received files |
| `channels/telegram.py` | Streaming via edit consumer, media capture refactor, thread repair import |
| `channels/tool_factory.py` | Delegated target resolution to `get_default_target()` |
| `agent.py` | Channel tool injection, `finish_reason` tracking, truncation warning |
| `app.py` | 5-channel imports, tunnel startup/shutdown, OAuth label fix |
| `launcher.py` | `JsApi.open_url()` for native external links |
| `prompts.py` | Removed 120+ lines of hardcoded tool instructions |
| `skills.py` | Tool guides system: `is_tool_guide()`, `_is_tool_guide_active()`, `get_manual_skills()`, linked tools in skill editor |
| `tools/image_gen_tool.py` | `_save_image_to_disk()` for all providers |
| `tools/telegram_tool.py` | **Deleted** — replaced by channel tool factory |
| `ui/sidebar.py` | Channel monitor panel, channel thread icons |
| `ui/settings.py` | Accounts tab (Google + X), Channels tab with dynamic panels, tunnel settings, skill tool linking |
| `ui/chat.py` | Card-based input layout, auto-scroll wheel/touch fix, tool guide filtering |
| `ui/status_bar.py` | Channel pill filtering |
| `ui/status_checks.py` | `check_channels()`, `check_tunnel()`, list-result flattening |
| `ui/head_html.py` | External link handler, viewport lock, paste fix |
| `ui/constants.py` | YouTube Shorts pattern, `SIDEBAR_MAX_THREADS = 10` |
| `ui/render.py` | YouTube Shorts embed regex |
| `ui/helpers.py` | Helper additions |
| `ui/home.py` | Layout cleanup |
| `ui/command_center.py` | Minor adjustments |
| `ui/terminal_widget.py` | Terminal widget updates |
| `ui/state.py` | State field update |
| `ui/task_dialog.py` | Task dialog tweaks |
| `tools/__init__.py` | Registry update |
| `tools/wiki_tool.py` | Minor cleanup |
| `requirements.txt` | 5 new deps: `slack-bolt`, `twilio`, `discord.py`, `pyngrok`, `qrcode` |
| `test_suite.py` | Sections 65–67, existing section updates |
| `integration_tests.py` | New integration tests |
| `.gitignore` | New ignore entries |
| `installer/thoth_setup.iss` | Installer updates |
| `installer/build_mac_app.sh` | Mac build updates |
| `docs/ARCHITECTURE.md` | Architecture doc updates |
| `bundled_skills/*.md` | Skill description trims |

---

## v3.14.0 — Multi-Provider Cloud, xAI Integration, Workflow Console & UI Polish

Thoth becomes truly **multi-provider** — Anthropic (Claude), Google (Gemini), and xAI (Grok) join OpenAI and OpenRouter as first-class cloud providers with key validation, model fetching, and live model pickers. **Image generation** expands to xAI's Grok Imagine and Google's Imagen 4 / Nano Banana families. A new **media storage architecture** replaces in-memory base64 with file-on-disk persistence and two-tier cleanup, laying the foundation for video generation. A new **Workflow Console** replaces the right drawer with a professional operations panel. The **terminal architecture** is refactored into a modular PTY bridge. **Prompt-injection defences** add 5-layer scanning. The UI receives a polish pass — auto-scroll, inline image rendering fixes, and sidebar refinements. Ships with **172 new tests** across 4 sections, bringing the total to **1526 PASS**, 0 FAIL, 3 WARN.

### ☁️ Multi-Provider Cloud Support

Anthropic, Google AI, and xAI are now first-class cloud providers alongside OpenAI and OpenRouter.

- **Anthropic (Claude)** — API key configuration, validation via `/v1/models`, paginated model fetching with `after_id`, context size from `max_input_tokens`, skip list for non-chat models (embed, tokenizer)
- **Google (Gemini)** — API key configuration, validation via Generative Language API, model fetching with pagination, skip list for non-chat models (embed, aqa, imagen, veo, tts)
- **xAI (Grok)** — API key configuration, validation via `/v1/language-models`, model fetching, Grok 4/3/2 context-size catalog (up to 2M tokens), non-chat model filtering (image/video generation models excluded from chat picker)
- **Provider-aware UI** — cloud status banner shows provider name and emoji (⬡ OpenAI, 💎 Google, 𝕏 xAI); `is_cloud_model()` expanded to detect all providers; model picker refreshes all configured providers
- **LLM instantiation** — `ChatAnthropic`, `ChatGoogleGenerativeAI`, and `ChatXAI` LangChain adapters with proper API key injection

### 🎨 Image Generation — xAI & Google Expansion

Image generation gains two new provider families and architectural improvements.

- **xAI Grok Imagine** — `grok-imagine-image` model with aspect ratio and resolution mapping; quality-to-resolution conversion (`low` → 1k, `high` → 2k)
- **Google Nano Banana** — `gemini-3.1-flash-image-preview`, `gemini-3-pro-image-preview`, `gemini-2.5-flash-image` via `generate_content` API with `response_modalities=['IMAGE']`; supports both generation and editing
- **Google Imagen 4** — `imagen-4.0-generate-001`, `imagen-4.0-fast-generate-001`, `imagen-4.0-ultra-generate-001` via dedicated `generate_images` API; generation only
- **Per-provider model picker** — Settings → Models shows only models for providers with configured API keys
- **Image cache preservation** — cached images now persist within the same thread across turns (no longer cleared on each message); only cleared on thread switch

### 🖥️ Workflow Console

The right drawer is redesigned as a professional operations panel.

- **Workflow Console** — renamed from "Workflows Command Center"; heading with "Background Agents" subtitle
- **5-section layout** — Running (with live progress bars and log), Approvals, Upcoming, Quick Launch (dropdown + Run / + New), Recent Runs
- **Auto-refresh** — 3-second timer syncs the workflow dropdown with running state
- **440px drawer width** — widened from 380px for comfortable content display

### 🖥️ Terminal Architecture

A modular terminal backend replacing inline shell rendering.

- **`terminal_bridge.py`** — PTY communication bridge between the UI and system shell
- **`terminal_pty.py`** — portable PTY backend with process lifecycle management
- **`ui/terminal_widget.py`** — NiceGUI terminal widget with scroll area and command history
- **Terminal panel removal** — the old inline terminal rendering block in `_handle_tool_done` is removed; shell output now shows in the standard tool expansion

### 🛡️ Prompt-Injection Defence

5-layer scanning protects against prompt injection attacks in tool outputs and user inputs.

- **Layer 1: Instruction override detection** — catches "ignore previous instructions", "you are now", "new system prompt" patterns
- **Layer 2: Role impersonation** — detects attempts to impersonate system, assistant, or admin roles
- **Layer 3: Data exfiltration** — flags suspicious URLs with long query strings, base64 segments, or encoded credentials
- **Layer 4: Encoding evasion** — detects base64-encoded instruction overrides and Unicode homoglyph substitution
- **Layer 5: Social engineering** — catches urgency phrases, authority claims, and compliance pressure

### 🔄 Auto-Scroll

Chat window auto-scroll now works reliably using a client-side MutationObserver pattern.

- **Default ON** — chat auto-scrolls to the bottom as tokens stream in
- **User override** — scrolling up more than 50px from the bottom disables auto-scroll; it stays where you put it
- **Auto-reset** — sending a new message or starting a new generation re-engages auto-scroll
- **Client-side only** — no Python round-trips; MutationObserver watches DOM changes and scrolls via native `scrollTop`, matching the pattern used by NiceGUI's own `ui.log` component

### � Media Storage Architecture

A new file-on-disk media system replaces the old in-memory base64 approach, unifying image and future video storage with two-tier persistence.

- **File-on-disk storage** — all media (generated images, captures, attachments) saved to `~/.thoth/media/{thread_id}/` with sequential filenames (`gen_001.png`, `cap_002.png`); sidecar `.media.json` tracks entries per message with type, path, and persist flag
- **Sidecar format v2** — `{version: 2, entries: [{idx, role, sig, media: [{type, path, persist}]}]}` replaces old `.images.json`; clean cut with no backward-compatibility code
- **Two-tier persistence** — Tier 1 (generated content: image gen, video gen, plugin output) survives thread deletion; Tier 2 (captures: vision, browser, filesystem, attachments) cleaned up with thread
- **Thread deletion cleanup** — deletes sidecar + Tier 2 files; preserves Tier 1 files on disk; removes empty media directories
- **6 image sources tagged** — Image Gen Tool (Tier 1), Vision Tool (Tier 2), Browser Tool (Tier 2), Filesystem Tool (Tier 2), Plugin `__IMAGE__` (Tier 1), User Attachments (Tier 2)
- **Hydration on thread load** — `_hydrate_thread_media()` reads files from disk and converts to base64 for display; replaces old in-memory-only approach

### 🐛 Bug Fixes

- **Inline image rendering** — `_handle_tool_done` now extracts `raw_name` from tool-done events and uses it for all tool identity checks (`generate_image`, `edit_image`, `browser_*`, `workspace_read_file`, `analyze_image`); previously these compared display names against raw function names and never matched, so generated images, browser screenshots, vision captures, and filesystem images were never rendered inline
- **Workflow "(paused)" label** — `_resume_pipeline()` and `_resume_graph_interrupted()` now strip the "(paused)" suffix from thread names on resume

### 🔧 Other Changes

- **Persistent logging** — `logging_config.py` with centralized configuration; Settings → Logging section with level picker and Open Folder button; Activity panel "Recent Logs" section
- **Knowledge graph entity editor** — `ui/entity_editor.py` for inline entity editing in the graph panel
- **Wiki vault expansion** — +213 lines of vault management improvements
- **Dream cycle tuning** — additional quality fixes validated by new test section
- **Sidebar polish** — wave hand icon shrunk (1.4 → 1.1rem), gear icon enlarged (1.25rem) and converted to icon-only round button; "Settings" text label removed
- **"Workflows Running"** — sidebar avatar badge renamed from "Tasks Running"
- **"No workflows running"** — empty-state placeholder renamed in Workflow Console
- **Browser tool** — +36 lines of browser automation additions
- **Memory tool** — +70 lines of memory operations
- **Shell tool** — +39 lines of safety classification improvements
- **Task tool** — persistent thread support in tool schemas
- **Requirements** — 6 new dependencies (`langchain-anthropic`, `langchain-google-genai`, `langchain-xai`, and others)

### 🧪 Tests

- **172 new tests** across 4 sections (50–51, 52 expansion, 57), bringing the total to **1526 PASS**, 0 FAIL, 3 WARN
- **Section 50: Prompt-Injection Defence** — 5-layer scanning: instruction override, role impersonation, data exfiltration, encoding evasion, social engineering; clean text passthrough; warning format validation
- **Section 51: Persistent Logging** — logging config, level picker, file handler, Settings UI section, Activity panel Recent Logs section
- **Section 52 expansion** — xAI provider, Google Imagen 4 + Nano Banana models, per-provider model registry, aspect ratio mapping, image cache thread preservation, key validation, model fetching
- **Section 57: Dream Cycle Tuning** — quality fix validations

### 📁 Files Changed

| File | Change |
|------|--------|
| **`logging_config.py`** | **New** — Centralized logging configuration |
| **`terminal_bridge.py`** | **New** — PTY communication bridge |
| **`terminal_pty.py`** | **New** — Portable PTY backend |
| **`ui/command_center.py`** | **New** — Workflow Console right drawer (5-section layout, auto-refresh, quick launch) |
| **`ui/entity_editor.py`** | **New** — Knowledge graph entity editor |
| **`ui/terminal_widget.py`** | **New** — Terminal widget component |
| `models.py` | Anthropic, Google, xAI providers — key validation, model fetching, LLM instantiation, context-size catalog |
| `api_keys.py` | New API key entries for Anthropic, Google, xAI |
| `tools/image_gen_tool.py` | xAI Grok Imagine, Google Imagen 4 + Nano Banana, per-provider model registry, image cache preservation |
| `ui/streaming.py` | Removed `_smart_scroll()`, terminal panel block; added `raw_tool_name` for tool identity checks; media persist tiers |
| `ui/chat.py` | MutationObserver auto-scroll injection; media persistence updates |
| `ui/sidebar.py` | "Workflows Running" badge; icon sizing polish; Settings button icon-only |
| `ui/home.py` | "Background Agents" subtitle; log viewer sizing; Recent Logs section |
| `ui/settings.py` | Anthropic/Google/xAI key sections; image-gen model picker; logging section |
| `ui/state.py` | `command_center_col` field; `_auto_scroll` removed |
| `ui/render.py` | Filename→base64 resolution; `__IMAGE__` marker rendering |
| `ui/helpers.py` | `persist_thread_media_state` rename; media persist flags |
| `ui/status_bar.py` | Status bar restructuring |
| `ui/status_checks.py` | OAuth health check improvements |
| `ui/graph_panel.py` | Entity editor integration |
| `ui/setup_wizard.py` | Wizard updates |
| `ui/task_dialog.py` | Task dialog additions |
| `agent.py` | `raw_name` in `tool_done` events; `_resolve_tool_display_name` mapping |
| `tasks.py` | "(paused)" label cleanup on resume; `_prepare_task_thread` refactor |
| `prompts.py` | Prompt-injection defence layers; prompt refinements |
| `threads.py` | `_MEDIA_DIR`, `save_thread_media()`, `load_thread_media()`, `save_media_file()`, `load_media_file()`, two-tier `_delete_thread` cleanup; thread summary fields |
| `knowledge_graph.py` | Graph refactoring |
| `memory_extraction.py` | Extraction updates |
| `dream_cycle.py` | Dream cycle tuning |
| `wiki_vault.py` | Vault expansion |
| `channels/telegram.py` | Channel updates |
| `tools/base.py` | Base tool changes |
| `tools/browser_tool.py` | Browser automation additions |
| `tools/memory_tool.py` | Memory operations |
| `tools/shell_tool.py` | Safety classification |
| `tools/task_tool.py` | Persistent thread in schemas |
| `tools/wiki_tool.py` | Wiki tool cleanup |
| `requirements.txt` | 6 new dependencies |
| `bundled_skills/*.md` | Skill description tweaks |
| `test_suite.py` | 172 new tests in sections 50–51, 52 expansion, 57 |
| `integration_tests.py` | New integration tests |
| `test_memory_e2e.py` | Memory e2e updates |

---

## v3.13.0 — Advanced Workflows, Approval Gates & Memory Overhaul

Tasks evolve into **advanced workflows** with step-based pipelines, conditional branching, and approval gates. The **dream cycle** gets a comprehensive quality overhaul — hub diversity caps, batch rotation, rejection caching, confidence decay, and Ollama busy checks. **Memory extraction** gains vague-type banning, relation pre-normalisation, and cross-source merge protection. **Document extraction** is hardened with entity caps, description quality gates, self-loop rejection, and a curated relation vocabulary that eliminates 96% of unknown-type warnings. Ships with **221 new tests** across 3 sections, bringing the total to **1354 PASS**, 0 FAIL, 1 WARN.

### 🔀 Advanced Workflow Builder

Tasks are renamed to **Workflows** throughout the application and gain a full pipeline builder with branching logic.

- **Step-based pipelines** — 5 step types: Prompt, Condition, Approval, Subtask, and Notify; each step can reference previous step output via `{{step.X.output}}` variables
- **Conditional branching** — `if_true` / `if_false` routing with expression operators: contains, regex, JSON path, and LLM evaluation
- **Approval gates** — workflows pause at approval steps and wait for human decision; configurable timeout with `if_approved` / `if_denied` routing
- **Webhook triggers** — workflows can be triggered via `POST /api/webhook/<task_id>` with auto-generated secrets for authentication
- **Task-completion triggers** — one workflow can trigger another on completion, enabling chained automation
- **Concurrency groups** — prevent parallel execution of related workflows; only one workflow per group runs at a time
- **Safety mode** — per-workflow setting: block destructive tools, require approval on destructive, or allow all; enforced across shell, task, and channel tools
- **Tools override** — per-step tool selection with auto-detection from prompt content
- **Agent-callable** — the task tool now accepts step definitions, triggers, safety mode, and concurrency group for programmatic workflow creation

### 🏗️ Workflow Builder UI

A redesigned task dialog with simple and advanced modes.

- **Simple/Advanced toggle** — simple mode preserves the existing single-prompt interface; advanced mode exposes the full pipeline builder
- **Step builder** — drag-to-reorder, delete, type-change for each step; visual condition builder with operator picker, JSON path input, and LLM question textarea
- **Variable insertion menu** — `{{step.X.output}}`, `{{date}}`, `{{time}}`, and context variables insertable via dropdown
- **Flow preview** — Mermaid diagram generated from step graph with refresh button
- **Validation** — required field checks, reference validation, and operator-specific rules before save

### ✋ Approval Gates

Built-in pause/resume for human decisions on destructive or high-stakes actions.

- **Pending approvals panel** — Activity tab shows pending approval cards with task name, message, and Approve / Deny buttons; auto-refreshes every 5 seconds
- **Sidebar badge** — orange count badge on the Home button when approvals are pending; compact approval strip above the thread list with quick-approve buttons
- **Multi-channel routing** — approval requests sent to configured channels (Telegram, desktop notifications) with inline keyboard buttons
- **Agent integration** — agent checks pending approvals before resuming; routes to `if_approved` or `if_denied` step based on user response

### 🧠 Dream Cycle Quality Overhaul

A comprehensive quality improvement to the dream inference engine, validated across three 5-cycle test rounds.

- **Hub diversity cap** — limits any single entity to at most 3 appearances across inferred pairs per cycle, preventing popular entities from monopolising inferences
- **Batch rotation** — stored offset with half-overlap ensures fresh entity pairs each cycle instead of re-evaluating the same 50 oldest entities
- **Rejection cache** — pairs rejected by the LLM are cached for 7 days in `dream_rejections.json`; avoids wasting LLM calls on previously rejected combinations
- **Pre-flight merge check** — before inferring a relation between entities A and B, checks if A's description already mentions B's subject (likely already merged); skips if so
- **Skip vague edges** — dream inference skips existing vague relation types (`related_to`, `associated_with`, etc.) when checking for existing connections
- **Multi-excerpt evidence** — inference prompt now receives multiple conversation excerpts per entity pair for richer context
- **Confidence decay** — new Phase 3 in the dream cycle: relations older than 90 days lose 10% confidence per cycle; relations below 0.3 are pruned automatically
- **Ollama busy check** — queries `/api/ps` before starting a dream cycle; defers if Ollama is actively serving a user request to avoid GPU competition
- **`uses` prompt tightening** — rule 6 in the inference prompt: "`uses` means actively employs as a tool, dependency, or platform — NOT merely mentions, searches for, or discusses"
- **🌙 Dream button** — manual dream cycle trigger in the graph panel; async execution with status notifications

### 🔬 Memory Extraction Hardening

Improvements to the background conversation extraction pipeline.

- **Vague-type ban** — `related_to`, `associated_with`, `connected_to`, `linked_to`, `has_relation`, `involves`, and `correlates_with` are rejected before saving, preventing noisy low-value edges
- **Relation pre-normalisation** — `normalize_relation_type()` is called before any checks (ban, confidence gate), ensuring aliases like `is_father_of` are canonicalised to `father_of` before evaluation
- **Cross-source merge protection** — when a document entity matches a personal entity via FAISS semantic search, the similarity threshold is raised from 0.80 to 0.90 to prevent impersonal document content from overwriting personal memories

### 📄 Document Extraction Improvements

Quality gates and relation vocabulary cleanup for the document map-reduce pipeline, validated by extracting 5 representative test documents (research paper, architecture doc, meeting notes, product spec, book chapter).

- **Curated relation vocabulary** — 6 new types added to `VALID_RELATION_TYPES`: `extracted_from`, `uploaded`, `builds_on`, `cites`, `extends`, `contradicts`; 4 alias mappings: `published_by → authored`, `implements → uses`, `used_by → uses`, `references → cites`; eliminates 96% of unknown-type warnings in existing document data
- **Prompt cleanup** — `DOC_EXTRACT_PROMPT` no longer suggests banned types (`related_to`, `associated_with`) or direction-confusing types (`used_by`); replaced with valid alternatives; confidence floor aligned from 0.5 to 0.6
- **Hub entity dedup** — `extract_from_document` checks for an existing media entity with `find_by_subject` before creating a new one; updates the existing hub on re-upload instead of creating a duplicate
- **Entity cap** — extracted entities capped at 12 per document; prevents LLM over-extraction on long documents
- **Min description length** — entities with descriptions shorter than 30 characters are rejected as thin stubs
- **Self-loop rejection** — `add_relation()` now blocks relations where source and target are the same entity (e.g. `Autonomous Agents → used_by → Autonomous Agents`)

### 🔧 Other Changes

- **Workflows rename** — "Tasks" renamed to "Workflows" throughout the UI (sidebar, home page, dialogs)
- **Web search tool** — replaced LangChain TavilySearchResults wrapper with direct TavilyClient API calls for faster execution
- **Shell tool safety** — enhanced destructive-command detection for safety-mode enforcement in workflows
- **Streaming robustness** — replaced silent exception swallowing with `logger.debug()` calls; pending tools tracked via dict instead of DOM search; Mermaid rendering uses `suppressErrors: true`
- **Compression mode** — removed "Smart" option; now "Off (default)" and "Deep (LLM)" only
- **Dream window picker** — interactive HH:00 time inputs for configuring the dream schedule
- **Extraction journal** — viewer button in Activity tab showing detailed extraction stats per thread
- **Dream journal** — expandable entries showing merges, enrichments, inferred relations, and errors per cycle
- **Graph panel** — "Show All" restyled as button; dream button added
- **Mac installer** — test files (`test_suite.py`, `test_memory_e2e.py`, `integration_tests.py`) and dev scripts (`_*.py`) excluded from build

### 🧪 Tests

- **221 new tests** across 3 sections (48–49), bringing the total to **1354 PASS**, 0 FAIL, 1 WARN
- **Section 48: Dream Cycle & Extraction Improvements** (13 tests, 48a–48am) — extraction vague-type rejection, extraction pre-normalisation, pre-flight merge check, `uses` prompt tightening, dream button in graph panel, Ollama busy check, confidence decay
- **Section 49: Document Extraction Improvements** (13 tests, 49a–49m) — document relation types in `VALID_RELATION_TYPES`, alias mappings, normalisation, self-loop rejection, prompt cleanup, hub entity dedup, entity cap, min description length, cross-source merge threshold, functional self-loop test, cross-window dedup merge test
- **5-document extraction verification** — research paper, architecture doc, meeting notes, product spec, book chapter; 49 entities, 101 relations, 0 unknown types, 0 self-loops, 0 banned types, 0 thin descriptions (perfect score)

### 📁 Files Changed

| File | Change |
|------|--------|
| `tasks.py` | Step-based pipelines, conditions, approvals, webhooks, triggers, concurrency groups, safety mode |
| `agent.py` | Approval-gate integration, step branching execution, safety-mode tool filtering |
| `dream_cycle.py` | 4-phase engine: hub cap, batch rotation, rejection cache, pre-flight merge, Ollama busy check, confidence decay |
| `memory_extraction.py` | Vague-type ban, relation pre-normalisation, cross-source merge threshold |
| `document_extraction.py` | Hub dedup, entity cap, min description length, quality gates |
| `knowledge_graph.py` | 6 new relation types, 4 aliases, self-loop rejection |
| `prompts.py` | Dream inference rules, DOC_EXTRACT_PROMPT relation cleanup + confidence floor |
| `ui/task_dialog.py` | Simple/advanced workflow builder, step editor, condition builder, flow preview |
| `ui/home.py` | Pending approvals panel, extraction journal, dream journal, workflows rename |
| `ui/sidebar.py` | Approval badge, approval strip |
| `ui/graph_panel.py` | Dream button, Show All button |
| `ui/settings.py` | Compression mode redesign, dream window time picker |
| `ui/streaming.py` | Logging, pending tools tracking, Mermaid robustness |
| `ui/render.py` | Minor rendering tweaks |
| `ui/head_html.py` | HTML additions |
| `ui/chat.py` | Minor fix |
| `ui/state.py` | State addition |
| `channels/telegram.py` | Multi-channel approval routing, safety mode enforcement |
| `channels/base.py` | Approval notification interface |
| `tools/shell_tool.py` | Safety classification for approval gates |
| `tools/task_tool.py` | Agent-callable workflow builder with steps schema |
| `tools/web_search_tool.py` | Direct TavilyClient API calls |
| `tools/base.py` | Tool registry updates |
| `tools/documents_tool.py` | Minor tweak |
| `tools/memory_tool.py` | Addition |
| `tools/registry.py` | Registry updates |
| `tools/wikipedia_tool.py` | Minor fix |
| `tools/gmail_tool.py` | Cleanup (−35 lines) |
| `notifications.py` | Approval notification support |
| `app.py` | Webhook trigger endpoint |
| `bundled_skills/task_automation/SKILL.md` | Advanced workflow documentation and examples |
| `installer/build_mac_app.sh` | Exclude test files from Mac build |
| `test_suite.py` | 221 new tests in sections 48–49 |

---

## v3.12.0 — Plugin System, Multi-Channel Architecture & Image Generation

Thoth gains a full **plugin architecture** with a built-in **marketplace**, a **multi-channel messaging framework** that abstracts Telegram behind a generic Channel ABC (ready for Slack, Discord, and more), a complete **Telegram upgrade** with voice transcription, photo analysis, document extraction, and emoji reactions, an **image generation tool** powered by OpenAI/OpenRouter, a **Google Account setup wizard**, and expanded **task delivery** to any channel. Ships with **168 new tests** across 8 sections, bringing the total to **1133 PASS**, 0 FAIL, 2 WARN.

### 🔌 Plugin Architecture

A self-contained plugin runtime in `plugins/` handles the full lifecycle — discovery, validation, sandboxing, loading, and teardown.

- **Plugin API** — `PluginAPI` bridge object and `PluginTool` base class are the only core imports a plugin needs; provides `get_config()`, `set_config()`, `get_secret()`, `set_secret()`, `register_tool()`, `register_skill()`
- **Manifest system** — each plugin declares metadata in `plugin.json`: ID, version, author, description, tools, skills, settings schema, API keys, and Python dependencies; validated against a strict schema (ID regex, semver, required fields)
- **Security sandbox** — static scan blocks `eval()`, `exec()`, `os.system()`, `subprocess`, and `__import__()`; import guard prevents loading from core modules (`tools`, `agent`, `models`, `ui`); `register()` call has a 5-second timeout
- **Dependency safety** — freezes core dependency versions before installing plugin deps; blocks downgrades that could break Thoth
- **State persistence** — enable/disable state and config values are stored in `plugin_state.json`; plugin API-key secrets use the OS credential store with metadata in `plugin_secrets.json` under `~/.thoth/`
- **Hot reload** — "Reload Plugins" button in Settings clears the registry and re-runs discovery without restarting the app; agent cache is invalidated automatically
- **Skill auto-discovery** — `SKILL.md` files in a plugin's `skills/` directory are detected and injected into the agent's system prompt alongside built-in skills
- **Version gating** — plugins declare `min_thoth_version`; loader rejects incompatible plugins with a clear error message

### 🏪 Plugin Marketplace

A browse-and-install marketplace powered by a GitHub-hosted `index.json` catalog.

- **Marketplace client** — fetches and caches the plugin index with TTL-based refresh; provides search, tag filtering, and update detection
- **Browse dialog** — NiceGUI dialog with search bar, tag filter pills, and one-click install buttons
- **Install/update/uninstall** — downloads plugin archives, validates before install, manages `~/.thoth/installed_plugins/`; duplicate installs rejected; security violations block installation
- **Update detection** — `check_updates()` compares installed versions against the marketplace index

### ⚙️ Plugin Settings UI

A dedicated **Plugins** tab in Settings for managing all installed plugins.

- **Card grid** — each plugin rendered as a card with icon, name, version badge, description, tool/skill count badges, and enable/disable toggle
- **Missing API key warnings** — cards show a warning badge when required secrets are not configured
- **Per-plugin config dialog** — opens plugin details with API key inputs, settings controls, tools/skills list, and actions (update, uninstall)
- **Empty state** — "No plugins installed" with a marketplace call-to-action

### 🔗 Plugin API v2

Plugin tools gain richer return types and safety metadata.

- **`_run()` method** — plugins can now override `_run()` instead of `execute()` for a cleaner interface; base class handles argument parsing and error wrapping
- **`background_allowed` flag** — plugin tools declare whether they are safe to run in background task workflows; defaults to `False`
- **`destructive` flag** — marks tools that perform irreversible actions; gated from background execution unless explicitly allowed
- **Rich returns** — tool results can include structured data (dicts, lists) that the agent interprets contextually

### 🖼️ Image Generation Tool

Generate and edit images via OpenAI/OpenRouter, rendered inline in chat.

- **`generate_image`** — creates images from text prompts; supports `gpt-image-1`, `gpt-image-1.5`, `gpt-image-1-mini` models with configurable size and quality
- **`edit_image`** — modifies existing images; sources: `"last"` (most recent generation), filename (from attachment cache), or file path on disk
- **Side-channel rendering** — `_last_generated_image` passed to UI streaming layer for inline display; cleared after use
- **Attachment cache** — pasted/attached images stored in `_image_cache` (populated by `ui/streaming.py`) so the agent can reference them by filename
- **Model selector** — configurable in Settings → Models; default `openai/gpt-image-1.5`

### 📡 Channel Architecture (Multi-Channel Foundation)

A generic channel abstraction that decouples messaging from any single platform.

- **`Channel` ABC** — abstract base class all channel adapters inherit from; lifecycle methods `start()`, `stop()`, `is_configured()`, `is_running()`; outbound methods `send_message()`, `send_photo()`, `send_document()`, `send_approval_request()`
- **`ChannelCapabilities`** — declarative feature flags per channel (photo in/out, voice in, document in, buttons, streaming, reactions, slash commands); UI and tool factory read capabilities to auto-generate tooling
- **`ConfigField`** — describes user-configurable fields that render automatically in the Settings UI
- **Channel registry** — `register()`, `all_channels()`, `running_channels()`, `configured_channels()`; central routing via `deliver(channel_name, target, text)` with validation
- **Shared media pipeline** — `channels/media.py` provides `transcribe_audio()` (faster-whisper), `analyze_image()` (Vision service), `extract_document_text()` (PDF/CSV/JSON/plain-text), and `save_inbound_file()` — reusable by any channel
- **Tool factory** — `channels/tool_factory.py` auto-generates LangChain tools (`send_{name}_message`, `send_{name}_photo`, `send_{name}_document`) for each registered channel based on its capabilities; Pydantic input schemas; multi-strategy file path resolution
- **Channel config** — `channels/config.py` provides per-channel key-value store in `~/.thoth/channels_config.json`

### 📱 Telegram Upgrade

Telegram evolves from a basic text relay into a full-featured channel with rich media handling.

- **Voice messages** — inbound voice/audio transcribed via faster-whisper through the shared media pipeline; transcript sent to agent as user text
- **Photo messages** — inbound photos analyzed via Vision service; analysis sent to agent with optional caption
- **Document handling** — inbound documents saved to `~/.thoth/inbox/`, text extracted (PDF, CSV, JSON, plain text), file path + extracted content + caption sent to agent as one message
- **Image generation delivery** — `_grab_generated_image()` retrieves the last generated image from the image gen side-channel and sends it as a photo in Telegram
- **Emoji reactions** — real-time status feedback using Telegram's native reaction API: 👀 (processing), 👍 (success), 💔 (error); graceful fallback if bot lacks permission
- **Interrupt approval** — tool calls requiring human approval render as inline keyboard buttons in Telegram (Approve / Deny)
- **Auto-recovery** — handles orphaned tool calls gracefully; offers fresh thread on persistent failures
- **Bot commands** — registered with BotFather for discoverability

### 🔑 Google Account Setup Wizard

A unified setup flow for Google OAuth (Gmail + Calendar) in the Settings UI.

- **Step-by-step wizard** — guides users through creating OAuth credentials, downloading `credentials.json`, and completing the authorization flow
- **Token health checks** — periodic validation (every 6 hours) with silent refresh; desktop notifications on token expiry
- **Unified section** — Gmail and Calendar OAuth managed together under a single "Google Account" settings section

### 📋 Task System Enhancements

- **Delivery channels** — tasks can route results to Telegram (or future channels) via `delivery_channel` / `delivery_target` fields with validation
- **Model override** — per-task LLM selection via `model_override` field
- **Persistent threads** — `persistent_thread_id` reuses the same conversation thread across task runs
- **Notify-only mode** — `notify_only` flag fires a notification without agent invocation
- **Skills override** — `skills_override` for per-task skill selection
- **Schema migration** — new columns added to tasks table with automatic migration from old `workflows.db`

### 🔗 Core Integration

The plugin system and channel framework touch a minimal set of core files.

- **`app.py`** — calls `load_plugins()` at startup; auto-starts configured channels; periodic OAuth token health check (every 6 hours)
- **`agent.py`** — injects plugin tools + channel tools into the LangChain tools list; plugin skills into the system prompt; `clear_agent_cache()` exported for plugin/channel reload
- **`ui/settings.py`** — Plugins tab, marketplace dialog, Google Account wizard, channel configuration sections

### 🐛 Bug Fixes

- **Telegram reactions not appearing** — 🔄/✅/❌ are not in Telegram's supported reaction set; swapped to 👀/👍/💔 which are supported natively
- **Image generation not shown in Telegram** — `_grab_generated_image()` now retrieves the side-channel image and sends it as a photo
- **"Tool limit reached" false message** — misleading error when tool calls completed normally; message removed
- **Document text extraction for Telegram** — inbound documents now have text extracted and included in the agent message
- **Plugin dependency install crash** — `install_dependencies()` returns `tuple[bool, str]` but installer called `.ok`/`.conflicts` on it; fixed with proper tuple unpacking
- **No auto-reload after marketplace install** — installed plugins now trigger full plugin reload + agent cache clear so tools are available immediately
- **Plugin tools not reaching agent after reload** — agent cache key only includes core tool names; `clear_agent_cache()` now called in both manual reload and marketplace install flows

### 🧪 Tests

- **168 new tests** across 8 sections (49–56), bringing the total to **1133 PASS**, 0 FAIL, 2 WARN
- **Section 49: Plugin System** (25 tests) — imports, manifest validation, PluginAPI, PluginTool, state, secrets, registry, security scan, full lifecycle, broken plugin handling, disabled plugins, skills prompt, unregister, state cleanup, agent/app source verification
- **Section 50: Plugin Settings UI** (7 tests) — UI module imports, `_get_missing_keys` logic, callability checks, settings wiring, AST parse validation
- **Section 51: Marketplace & Installer** (19 tests) — marketplace parse/search/tags/entries, installer install/update/uninstall, duplicate rejection, security violation blocking, update detection
- **Section 52: Image Generation Tool** (31 tests) — model registry, provider detection, input schemas, generate/edit tool creation, side-channel image retrieval, attachment cache, base64 data-URI rendering, config parsing
- **Section 53: Plugin API v2** (17 tests) — `_run()` override, `background_allowed`/`destructive` flags, rich return types, backward compatibility with `execute()`
- **Section 54: Google Account Setup** (17 tests) — OAuth wizard flow, token validation, credential file handling, unified settings section, periodic health check
- **Section 55: Channel Infrastructure** (26 tests) — Channel ABC, ChannelCapabilities, ConfigField, registry lifecycle, media pipeline (transcribe/analyze/extract), tool factory generation, delivery routing and validation
- **Section 56: Telegram Phase 1** (26 tests) — voice/photo/document inbound handling, reaction emoji (👀/👍/💔), image gen delivery, interrupt buttons, auto-recovery, bot command registration

### 🔄 Other Changes

- **License** — switched from MIT to Apache 2.0 across the entire project
- **`channels/email.py` removed** — replaced by the generic channel architecture
- **`ui/render.py`** — `render_image_with_save()` for inline image thumbnails with download; `autolink_urls()` for bare URL wrapping
- **`ui/streaming.py`** — image generation side-channel capture; tool result image extraction pipeline
- **`ui/helpers.py`** — thread reload now filters empty-content AI messages that caused rendering errors

### 📁 Files Changed

| File | Change |
|------|--------|
| **`plugins/__init__.py`** | **New** — Package init; re-exports `load_plugins` and `get_load_summary` |
| **`plugins/api.py`** | **New** — Plugin author API: `PluginAPI` bridge and `PluginTool` base class |
| **`plugins/loader.py`** | **New** — Plugin discovery, validation, security scan, loading with timeout |
| **`plugins/manifest.py`** | **New** — Manifest parser and schema validator for `plugin.json` |
| **`plugins/registry.py`** | **New** — Plugin tool/skill registry with collision detection |
| **`plugins/state.py`** | **New** — State persistence for enable/disable, config, and secrets |
| **`plugins/sandbox.py`** | **New** — Dependency safety: freeze core deps, block downgrades |
| **`plugins/installer.py`** | **New** — Install, update, uninstall; fixed tuple unpacking in `_install_plugin_deps()` |
| **`plugins/marketplace.py`** | **New** — Marketplace client: fetch index, search, check updates |
| **`plugins/ui_settings.py`** | **New** — Plugins tab: card grid, reload button, missing key warnings; `clear_agent_cache()` on reload |
| **`plugins/ui_plugin_dialog.py`** | **New** — Per-plugin config dialog: details, API keys, settings, actions |
| **`plugins/ui_marketplace.py`** | **New** — Marketplace browse dialog; `_reload_plugins_and_agent()` auto-reload after install |
| **`channels/base.py`** | **New** — Channel ABC, `ChannelCapabilities`, `ConfigField` |
| **`channels/registry.py`** | **New** — Channel registry: register, discover, route, validate delivery |
| **`channels/media.py`** | **New** — Shared media pipeline: transcribe, analyze, extract, save |
| **`channels/tool_factory.py`** | **New** — Auto-generate LangChain tools per channel from capabilities |
| **`channels/config.py`** | Per-channel key-value config store |
| **`channels/telegram.py`** | Full upgrade: voice/photo/document inbound, reactions, image gen delivery, interrupt buttons |
| **`channels/email.py`** | **Removed** — replaced by generic channel architecture |
| **`tools/image_gen_tool.py`** | **New** — Image generation + editing via OpenAI/OpenRouter with side-channel rendering |
| **`tools/__init__.py`** | Added `image_gen_tool` import for registry auto-registration |
| **`app.py`** | Plugin loading, channel auto-start loop, periodic OAuth health check |
| **`agent.py`** | Plugin + channel tool injection; `clear_agent_cache()` export; background workflow gating |
| **`tasks.py`** | Delivery channels, model override, persistent threads, notify-only, skills override, schema migration |
| **`ui/settings.py`** | Plugins tab, marketplace dialog, Google Account wizard, channel config sections |
| **`ui/render.py`** | `render_image_with_save()`, `autolink_urls()` for inline images and URL linking |
| **`ui/streaming.py`** | Image gen side-channel capture, tool result image extraction |
| **`ui/helpers.py`** | Thread reload filters empty-content AI messages |
| **`ui/chat.py`** | Minor fix for drag-drop handler |
| **`ui/home.py`** | Removed legacy email status references |
| **`ui/status_checks.py`** | Removed legacy email health-check pill |
| **`LICENSE`** | MIT → Apache 2.0 |
| **`NOTICE`** | **New** — Apache 2.0 attribution file |
| **`test_suite.py`** | 168 new tests in sections 49–56 |

---

## v3.11.0 — Wiki Vault, Dream Cycle, Document Extraction & Knowledge Consolidation

Three major knowledge systems land in this release. **Wiki Vault** exports the entire knowledge graph as an Obsidian-compatible markdown vault with YAML frontmatter, wiki-links, and per-type indexes. **Dream Cycle** runs nightly background refinement — merging duplicate entities, enriching thin descriptions from conversation context, and inferring missing relationships — with a three-layer anti-contamination system that prevents cross-entity fact-bleed. **Document Knowledge Extraction** processes uploaded documents through a map-reduce LLM pipeline, extracting entities and relations into the knowledge graph with full source provenance. The Settings UI consolidates all knowledge features under a unified **Knowledge tab**, the graph panel gains source filtering and recency glow, and the status bar grows to 17 health-check pills.

### 📚 Wiki Vault (Obsidian Export)

The knowledge graph can now be exported as a structured markdown vault, compatible with Obsidian, VS Code, and any markdown editor.

- **Vault structure** — entities grouped by type (`wiki/person/`, `wiki/project/`, `wiki/event/`, etc.) with one `.md` file per entity; sparse entities (<20 chars) roll up into `_index.md` per type; per-type indexes and a master `index.md` auto-generated on rebuild
- **YAML frontmatter** — each article includes `id`, `type`, `subject`, `aliases`, `tags`, `source`, `created`, `updated` metadata
- **Wiki-links** — related entities linked via `[[Entity Name]]` syntax, enabling Obsidian backlinks and graph view
- **Connections section** — outgoing and incoming relations listed with arrow notation
- **Live export** — entities are exported on save (≥20 chars), deleted on entity removal, and rebuilt on batch operations
- **Search** — full-text search across all `.md` files with title, snippet, and entity ID results
- **Conversation export** — any thread can be exported as a vault-compatible markdown file
- **Agent tool** — 5 sub-tools (`wiki_search`, `wiki_read`, `wiki_rebuild`, `wiki_stats`, `wiki_export_conversation`) let the agent interact with the vault
- **Settings UI** — enable/disable toggle, vault path configuration with Browse button, stats display, rebuild and open-folder buttons

### 🌙 Dream Cycle (Nightly Knowledge Refinement)

A background daemon refines the knowledge graph during idle hours, running three non-destructive operations.

- **Duplicate merge** — entities with ≥0.93 semantic similarity and same type are merged; LLM synthesizes the best description, aliases are unioned, relations re-pointed to the survivor
- **Description enrichment** — thin entities (<80 chars) appearing in 2+ conversations get richer descriptions from conversation context and relationship graph
- **Relationship inference** — co-occurring entity pairs with no existing edge are evaluated for a meaningful connection (tagged `source="dream_infer"`)
- **Three-layer anti-contamination** — (1) sentence-level excerpt filtering extracts only sentences mentioning the target entity, (2) deterministic post-enrichment cross-entity validation scans LLM output for unrelated entity subjects and rejects contaminated results before DB write, (3) strengthened prompt with concrete negative examples and subject-name substitution
- **Subject-name guard** — entities with different normalized subjects require ≥0.98 similarity to merge, preventing false merges of distinct people/concepts
- **Configurable window** — default 1–5 AM local time; checks every 30 minutes if conditions met (enabled, in window, idle, not yet run today)
- **Dream journal** — all operations logged to `~/.thoth/dream_journal.json` with cycle ID, summary, and duration; viewable in the Activity tab
- **Settings UI** — enable/disable toggle, window display, last run summary in the Knowledge tab
- **Status pill** — new Dream Cycle health-check pill shows enabled state and last run time

### 📄 Document Knowledge Extraction (Map-Reduce Pipeline)

Uploaded documents are now processed through a three-phase LLM pipeline that extracts structured knowledge.

- **Map phase** — document split into ~6K-char windows; each window summarized to 3–5 sentences
- **Reduce phase** — window summaries combined into a coherent 300–600 word article
- **Extract phase** — core entities and relations pulled from the final article; 3–8 entities per document
- **Hub entity** — the document itself is saved as a `media` entity; extracted entities linked via `extracted_from` relation for provenance
- **Cross-window dedup** — entities with the same subject across windows are merged before saving
- **Live progress** — status bar shows pulsing progress pill with phase indicator, progress bar, queue count, and stop button (updates every 2 seconds)
- **Background queue** — documents queued for processing; worker thread handles one at a time
- **New file formats** — document upload now supports `.md`, `.html`, and `.epub` in addition to PDF, DOCX, and TXT
- **Per-document cleanup** — individual document delete button removes vector store entries and all extracted entities with matching source tag; bulk "Clear all documents" removes everything with `document:*` prefix

### 🧠 Knowledge Tab Consolidation

All knowledge management features are unified under a single **Knowledge** settings tab.

- **Renamed** — "Memory" tab → "Knowledge" tab throughout settings, home Activity panel, and status pills
- **Unified sections** — Memory Extraction settings, Wiki Vault settings, Dream Cycle settings, and Danger Zone all in one place
- **Activity panel** — shows extraction counters (threads scanned, entities saved, islands repaired), Dream Cycle window/status/last run, and up to 3 recent dream journal entries
- **Danger zone** — "Delete all knowledge" now clears entities, vector store, and wiki vault folder in one operation with confirmation dialog

### 🕸️ Knowledge Graph Visualization Enhancements

The graph panel gains filtering tools and visual indicators for entity provenance and recency.

- **Source filter pills** — toggleable `💬 chat` and `📄 documents` buttons filter nodes by origin
- **Recency glow** — node border width and color reflect how recently the entity was updated: bright amber (≤7 days), orange (7–30 days), dim brown (30–90 days), stale grey (90+ days)
- **User hub toggle** — show or hide the central User node
- **Hide unlinked toggle** — hide entities connected only to the User node, revealing natural clusters
- **Source border style** — document-sourced entities render with dashed borders
- **Detail card** — now shows source label and recency (e.g., "📄 document · 1 day ago")
- **Edge IDs** — `graph_to_vis_json()` now includes `id` field on edges for stable updates

### 🔗 Memory Tool Improvements

- **Subject-name arguments** — `link_memories` and `explore_connections` now accept entity **names** (preferred) instead of hex IDs; `_resolve_entity()` helper looks up by name first, falls back to ID
- **Contradiction detection** — `save_memory` runs LLM-based contradiction check before updating; if a conflict is detected, the agent returns a warning and asks the user which version is correct
- **Cross-entity overwrite guard** — system prompt guardrail prevents `update_memory` from overwriting a memory belonging to a different subject than the one being discussed
- **Retry on parallel calls** — `link_memories` includes 0.5s retry delay for parallel tool invocations that race against entity creation

### 🔧 Rendering Fixes

- **Mermaid diagram extraction** — fenced mermaid blocks are now extracted from text *before* `markdown2` processing (which was mangling them), rendered as `<pre class="mermaid">` elements, and processed by `mermaid.js` with a 100ms post-render delay
- **Streaming finalization** — all streamed messages now get unconditionally re-rendered at finalization (was previously gated on YouTube/mermaid detection), fixing code block syntax highlighting that only appeared on refresh

### 📊 Status Monitor Updates

- **17 health-check pills** — 3 new checks for Dream Cycle, TTS (Kokoro), and Wiki Vault; total up from 14
- **Renamed** — "Memory" pill → "Knowledge" pill
- **Tab routing fixes** — Disk pill now links to System tab; FAISS Index pill no longer links anywhere (informational only)
- **Extraction progress pill** — live document extraction progress with phase, bar, queue count, and stop button

### 📋 Bundled Skills Updated

- **Knowledge Base** — new bundled skill guiding the agent through the unified knowledge system (graph + documents + wiki)
- **Self-Reflection** — updated to reference `wiki_search` and `wiki_rebuild` for the reflection cycle
- **Deep Research** — added "Check Existing Knowledge" and "Save Key Findings" steps
- **Brain Dump** — added "Check Existing Knowledge" step to prevent duplicating facts
- **Meeting Notes** — references knowledge graph and wiki linking
- **Tool fields removed** — `tools:` field removed from all updated skill frontmatters (skills auto-discover tools)

### 🧪 Tests

- **974 PASS**, 0 FAIL, 1 WARN (up from 886 in v3.10.0)
- New: Wiki Vault (74 tests), Auto-Recall improvements, Wiki Tool (5 sub-tools), Bundled Skills validation, Document Knowledge Extraction (map-reduce, dedup, queue, cleanup), Wiki Cleanup & Knowledge Tab consolidation, Dream Cycle (config, journal, safety checks, 14 assertions), Status monitor count updates

### 📁 Files Changed

| File | Change |
|------|--------|
| **`wiki_vault.py`** | **New** — Obsidian-compatible markdown vault export: per-entity articles, YAML frontmatter, wiki-links, indexes, search, conversation export |
| **`tools/wiki_tool.py`** | **New** — Agent tool with 5 sub-tools: wiki_search, wiki_read, wiki_rebuild, wiki_stats, wiki_export_conversation |
| **`dream_cycle.py`** | **New** — Nightly knowledge refinement daemon: merge, enrich, infer with 3-layer anti-contamination, configurable window, dream journal |
| **`document_extraction.py`** | **New** — Background map-reduce LLM pipeline: split → summarize → extract entities; queue-based with live progress |
| **`bundled_skills/knowledge_base/SKILL.md`** | **New** — Bundled skill for the unified knowledge system |
| **`prompts.py`** | 8 new prompt templates: DOC_MAP/REDUCE/EXTRACT, DREAM_MERGE/ENRICH/INFER, updated EXTRACTION_PROMPT (10 entity types), cross-entity guardrail in UPDATING MEMORIES, search_documents→documents fix |
| **`knowledge_graph.py`** | `delete_entities_by_source()`, `delete_entities_by_source_prefix()`, `repair_graph_islands()`, edge IDs in vis JSON, `_updated_at`/`_source` fields on nodes, wiki vault auto-export on save/delete |
| **`documents.py`** | New loaders for `.md`, `.html`, `.epub`; `remove_document()` with source cleanup |
| **`tools/memory_tool.py`** | `_resolve_entity()` name-first lookup, `_check_contradiction()` LLM call, subject-name arguments on link/explore, 0.5s retry |
| **`memory_extraction.py`** | Calls `repair_graph_islands()`, extraction status counters (threads_scanned, entities_saved, islands_repaired) |
| **`ui/settings.py`** | Knowledge tab consolidation (Memory+Wiki+Dream Cycle), document upload triggers extraction queue, per-doc delete, Wiki Vault section, Dream Cycle section, danger zone clears wiki |
| **`ui/home.py`** | Activity panel: extraction counters, Dream Cycle status/journal, renamed Memory→Knowledge |
| **`ui/graph_panel.py`** | Source filter pills, recency glow, user hub toggle, hide unlinked toggle, source border style, detail card enhancements |
| **`ui/render.py`** | `_MERMAID_FENCE_RE`, `_split_mermaid()`, mermaid extraction before markdown2, `<pre class="mermaid">` rendering |
| **`ui/streaming.py`** | Unconditional re-render at finalization, `mermaid.run()` with 100ms delay |
| **`ui/status_bar.py`** | Document extraction progress pill with phase/bar/stop button |
| **`ui/status_checks.py`** | 3 new checks (Dream Cycle, TTS, Wiki Vault), Memory→Knowledge rename, Disk→System tab, FAISS unlinked |
| **`ui/chat.py`** | Drag-drop safety timer, document-level drop handler with Quasar guard |
| **`app.py`** | `start_dream_loop()` at startup |
| **`tools/__init__.py`** | `wiki_tool` import for registry auto-registration |
| **`bundled_skills/self_reflection/SKILL.md`** | References wiki_search + wiki_rebuild, removed tools field |
| **`bundled_skills/deep_research/SKILL.md`** | Added Check Existing Knowledge + Save Key Findings steps |
| **`bundled_skills/brain_dump/SKILL.md`** | Added Check Existing Knowledge step |
| **`bundled_skills/meeting_notes/SKILL.md`** | References knowledge graph + wiki linking |
| **`test_suite.py`** | 88 new tests across 7 sections (42–48); check count updates |
| **`integration_tests.py`** | New integration tests for document extraction + wiki vault |

---

## v3.10.0 — Status Monitor, Mermaid Diagrams, Image Persistence, Vision Files & Rich PDF Export

The home screen gets an interactive **status monitor panel** — a frosted-glass bar with an animated avatar, 14 health-check pills, and a one-click diagnosis button. Images now **survive thread reload** — pasted, captured, and attached images are persisted in per-thread sidecar files and rehydrated when you revisit a conversation. **Mermaid diagram rendering** brings flowcharts, sequence diagrams, and state diagrams to life inline in chat via mermaid.js. The **vision tool** gains `source='file'` for analyzing workspace image files by path, and the **filesystem tool** displays images inline when read. **PDF export** is upgraded to Playwright (headless Chromium) for full Unicode, emoji, chart, and styled markdown support. **OAuth token health checks** proactively validate Gmail and Calendar tokens at startup with silent refresh and periodic re-validation. A rewritten **Arxiv tool**, **clipboard image paste**, **right-click context menu** (pywebview), and a knowledge graph **opacity-based filter** round out the release.

### 📊 Status Monitor Panel

- **Animated avatar** — customizable emoji with conic-gradient spinning ring, ECG-synced glow pulses, and subtle wobble; ring color picker with 15 presets; config persisted in `~/.thoth/user_config.json`
- **14 health-check pills** — two centered rows covering Ollama, Active Model, Cloud API, Email, Telegram, Gmail OAuth, Calendar OAuth, Task Scheduler, Memory Extraction, Disk Space, Threads DB, FAISS Index, Document Store, and Network; color-coded (green/amber/red/grey) with tooltip detail
- **Click-to-settings** — clicking any pill opens the relevant settings tab
- **Diagnosis button** — runs all 14 checks on demand (icon spins during execution), opens a dialog with expandable results per service and a copy-to-clipboard report
- **ECG background** — animated heart-rate-monitor line scrolls behind the frosted-glass panel
- **Light/heavy check split** — 4 instant checks (Ollama, Model, Cloud API, Memory Extraction) always fresh; 10 heavier checks (network, OAuth, disk, DB) cached for 5 minutes

### 🖼️ Image Persistence

Images in chat messages now survive thread reload and app restart.

- **Per-thread sidecar files** — image payloads (base64) are saved to `~/.thoth/thread_ui/<thread_id>.images.json` alongside conversation checkpoints
- **Signature-based hydration** — on reload, images are matched back to their messages using content signatures with index fallback for checkpoint-reconstructed user messages
- **All image types covered** — pasted images, vision captures, browser screenshots, and file attachments are all persisted
- **Cleanup on delete** — sidecar files are removed when a thread is deleted
- **MIME-aware data URIs** — PNG, JPEG, GIF, and WebP images are detected by magic bytes and rendered with the correct MIME type

### 📊 Mermaid Diagram Rendering

Mermaid diagrams now render as interactive visual diagrams inline in chat.

- **mermaid.js integration** — bundled `static/mermaid.min.js` loaded in head HTML with `securityLevel: 'strict'` and dark theme
- **Auto-fence detection** — `_auto_fence_mermaid()` in `ui/render.py` detects unfenced Mermaid syntax (graph, flowchart, sequenceDiagram, classDiagram, erDiagram, stateDiagram, gantt, mindmap, timeline, pie) and wraps it in ` ```mermaid ` fences before rendering
- **Streaming support** — `_format_assistant_markdown()` chains auto-fence + URL auto-linking on all streaming `set_content()` calls
- **Post-render swap** — after markdown rendering, `<pre><code class="language-mermaid">` blocks are swapped to `<div class="mermaid-rendered">` and processed by `mermaid.run()`
- **Chart tool guard** — requests for Mermaid diagram types (flow, sequence, state, ER, etc.) in `create_chart` are caught early with a helpful error message redirecting to fenced Mermaid blocks

### 👁️ Vision: Image File Analysis

The vision tool now analyzes image files in the workspace without needing a camera or screen capture.

- **`source='file'` parameter** — new source option on `analyze_image` with `file_path` argument for workspace-relative or absolute paths
- **Path resolution** — tries absolute path, then workspace root (from filesystem tool config), then current working directory
- **Prompt routing** — system prompt updated to guide the model: use `source='file'` for workspace images, don't re-analyze already-attached images
- **Filesystem inline display** — `workspace_read_file` on image files (PNG, JPEG, GIF, WebP, BMP, TIFF, SVG) displays the image inline in chat and returns a hint to use `analyze_image` for content analysis

### 📄 Rich PDF Export

PDF export upgraded from basic fpdf2 text to full-fidelity Playwright rendering.

- **Playwright-first** — conversation export and `export_to_pdf` filesystem tool both use headless Chromium for full Unicode, emoji, embedded images, Plotly charts, styled markdown tables, and syntax-highlighted code blocks
- **Automatic fallback** — if Playwright is unavailable, falls back to the basic fpdf2 text-only renderer
- **Separate browser instance** — PDF rendering uses `headless=True` in a thread pool worker — does not interfere with the visible BrowserTool browser
- **Professional styling** — A4 layout, system fonts, color-coded roles (blue for User, gold for Thoth), collapsible tool-result blocks, responsive images

### 🔑 OAuth Token Health Checks

Gmail and Calendar OAuth tokens are now proactively monitored.

- **Startup check** — on launch, enabled Gmail/Calendar tools have their tokens validated; expired access tokens are silently refreshed
- **Periodic re-check** — APScheduler job runs every 6 hours to catch tokens that expire mid-session
- **Granular status** — `check_token_health()` on both tools returns `valid`, `refreshed`, `expired`, `missing`, or `error` with detail
- **Settings UI feedback** — Gmail and Calendar settings tabs show token status (healthy, refreshed, expired, error) instead of a generic "✅ Authenticated"
- **User-facing warnings** — expired tokens trigger desktop notifications and in-app toasts with re-authentication instructions

### 📚 Arxiv Tool Rewrite

The Arxiv tool is rewritten from scratch — no longer uses `ArxivRetriever`.

- **Direct `arxiv` package** — uses `arxiv.Client` with rate-limiting (`delay_seconds=3.0`) and retries
- **Newest-first sorting** — results sorted by `SubmittedDate` descending
- **Rich output** — title, authors (truncated at 5 with "et al."), published date, primary category, abstract, full-text HTML link, PDF link, and source URL per result
- **Version-stripped HTML URLs** — `arxiv.org/html/<id>` links strip the version suffix for clean access
- **Query syntax hints** — tool description mentions `ti:`, `au:`, `abs:`, `cat:` arXiv query syntax

### 📋 Clipboard Image Paste

- **Ctrl+V paste support** — paste images directly from the clipboard into chat; images are converted to file uploads with timestamped names (e.g. `pasted_image_1712345678.png`)
- **Singleton listener** — paste handler installs once and reads the dynamic upload widget ID, surviving thread switches without duplicate bindings

### 🖱️ Right-Click Context Menu (pywebview)

- **Custom context menu** — Cut, Copy, Paste, and Select All in the native desktop window, since pywebview suppresses the browser's default context menu
- **pywebview-only** — only activates inside pywebview; normal browsers keep their native context menu
- **Clipboard integration** — Paste reads from `navigator.clipboard` and inserts via `execCommand`

### 🕸️ Knowledge Graph Filter Overhaul

- **Opacity-based filtering** — search and entity-type filters now dim non-matching nodes/edges (opacity 0.12) instead of rebuilding the entire network, preserving layout stability and spatial context
- **Edge dimming** — edges between non-matching nodes fade to 0.06 opacity; edges connecting two matching nodes stay fully visible

### 🔧 Other Improvements

- **Immediate user message rendering** — file attachments are now processed asynchronously; the user message (with 📎 badges and image thumbnails) appears instantly while vision analysis runs in the background with a "🔍 Analyzing image..." indicator
- **Browser screenshot persistence** — browser screenshots taken during tool execution are added to `captured_images`, persisted via the image sidecar system, and restored on reload
- **Terminal chevron fix** — inline terminal panel expand/collapse chevron direction corrected (was inverted)
- **Drag-and-drop singleton** — drag-and-drop file handler installs once and reads the dynamic upload widget ID, preventing duplicate handlers across thread switches
- **Context window minimum** — minimum context size raised from 4K to 16K tokens; legacy values below 16K auto-clamp
- **Notify-only tasks** — tasks with `notify_only` flag skip thread creation, reducing clutter for simple timer/notification tasks
- **Skill editor simplified** — removed tool-dependency checkboxes from the skill editor UI (tools declared in SKILL.md frontmatter are informational, not enforced)

### 🧪 Tests

- **886 PASS**, 0 FAIL, 1 WARN (up from 842 in v3.9.0)
- New: Status monitor panel (20 tests), OAuth token health checks (7 tests), Arxiv tool rewrite (6 tests), image persistence & hydration, Mermaid auto-fence, PDF export (Playwright + fallback), filesystem image display, vision file analysis, streaming format pipeline, badge parsing

### 📁 Files Changed

| File | Change |
|------|--------|
| **`ui/status_checks.py`** | **New** — 14 health-check functions with `CheckResult` dataclass, `ALL_CHECKS`/`LIGHT_CHECKS`/`HEAVY_CHECKS` registries |
| **`ui/status_bar.py`** | **New** — Status bar UI: avatar, pills, diagnosis dialog, ECG animation, avatar picker |
| **`ui/home.py`** | Logo replaced with `build_status_bar()` call; `open_settings` callback wired in |
| **`threads.py`** | Per-thread image sidecar I/O (`save_thread_ui_images`, `load_thread_ui_images`, `_thread_ui_images_path`); cleanup in `_delete_thread` |
| **`ui/helpers.py`** | `persist_thread_image_state()`, `_hydrate_thread_images()` with signature + index matching; `strip_file_context` badge parsing for "ALREADY ANALYZED" markers; Playwright-based `_render_pdf_playwright()` conversation PDF export with `_build_conversation_html()`; fpdf2 fallback |
| **`ui/render.py`** | `_img_data_uri()` MIME detection; `_auto_fence_mermaid()` with `_MERMAID_START_RE` and `_is_mermaid_continuation_line()`; Mermaid post-render JS swap; wired into `render_text_with_embeds` and `render_message_content` |
| **`ui/streaming.py`** | `_format_assistant_markdown()` chains auto-fence + autolink on all streaming content; `_img_data_uri()` for screenshot display; `persist_thread_image_state` calls after user/assistant messages; filesystem image display via `get_and_clear_displayed_image()`; immediate user message rendering with async file processing; Mermaid post-render JS |
| **`ui/chat.py`** | Clipboard image paste JS listener; drag-and-drop singleton fix; `persist_thread_image_state` on detached generation reattach; terminal chevron direction fix |
| **`ui/head_html.py`** | `mermaid.min.js` script tag + `mermaid.initialize()` with dark theme and strict security; `.mermaid-rendered` CSS; right-click context menu JS (pywebview-only) |
| **`ui/graph_panel.py`** | Opacity-based filter/search using `ds.update()` instead of network rebuild |
| **`ui/settings.py`** | Gmail/Calendar token health status display; skill editor: removed tool-dependency checkboxes, moved Create button to top |
| **`tools/arxiv_tool.py`** | Full rewrite — `execute()` using `arxiv.Client` directly; removed `get_retriever`/`ArxivRetriever`; newest-first sorting, HTML links, rate limiting |
| **`tools/chart_tool.py`** | `_MERMAID_DIAGRAM_TYPES` guard in `_create_chart`; updated tool description to exclude Mermaid |
| **`tools/filesystem_tool.py`** | Image file inline display via `_last_displayed_image` buffer + `get_and_clear_displayed_image()`; Playwright-first `export_to_pdf` with fpdf2 fallback |
| **`tools/vision_tool.py`** | `source='file'` + `file_path` parameter on `analyze_image`; updated schema and description |
| **`tools/gmail_tool.py`** | `_check_google_token()` with silent refresh; `check_token_health()` method |
| **`tools/calendar_tool.py`** | `_check_google_token()` with silent refresh; `check_token_health()` method |
| **`tools/memory_tool.py`** | `explore_connections` description updated to "Mermaid graph diagram" |
| **`tools/browser_tool.py`** | Minor cleanup |
| **`vision.py`** | `source='file'` support in `capture_and_analyze()`; `_analyze_from_file()` and `_resolve_image_path()` helpers; source-aware question prefixes |
| **`app.py`** | `_check_oauth_tokens()` startup check; `_periodic_oauth_check()` scheduled every 6 h; passes `open_settings` to `build_home()` |
| **`models.py`** | Removed 4K/8K context options; auto-clamp legacy values below 16K |
| **`prompts.py`** | Vision `source='file'` routing; attached image "do NOT re-analyze" guidance; `workspace_read_file` image support mention |
| **`tasks.py`** | `notify_only` tasks skip thread creation |
| **`skills.py`** | Removed tool-dependency enforcement from `update_skill`/`create_skill` |
| **`ui/export.py`** | Minor fix |
| **`ui/sidebar.py`** | Minor update |
| **`ui/setup_wizard.py`** | Minor fix |
| **`static/mermaid.min.js`** | **New** — bundled Mermaid.js library |
| **`test_suite.py`** | 46 new tests covering status monitor (20), OAuth, Arxiv, image persistence, Mermaid, PDF, filesystem images, vision files, streaming |
| **`README.md`** | Updated for all new features; test badge 842→868; version references updated |

---

## v3.9.0 — Modular UI, Thinking Models & Cloud Model Expansion

Thoth's monolithic 6,500-line frontend is now a **clean modular architecture** — `app.py` + a `ui/` package of 15 focused modules. **Thinking model support** lands with full reasoning-token extraction, collapsible thinking bubbles, and persistence across thread reloads. **OpenRouter gets first-class support** via `ChatOpenRouter`, and a new **Data Analyst** bundled skill rounds out the skill library to 10. Multiple rendering fixes (URL auto-linking, YouTube embeds) and a privacy improvement round out the release.

### 🏗️ UI Modularization

The monolith `app_nicegui.py` (6,535 lines) has been replaced by `app.py` + `ui/` package using a strangler-fig migration pattern.

- **15 focused modules** — `state.py` (dataclasses), `constants.py`, `head_html.py`, `helpers.py` (config, file processing, exports), `render.py` (message rendering), `streaming.py` (generation consumer, send/interrupt), `setup_wizard.py`, `settings.py`, `graph_panel.py` (knowledge graph vis), `sidebar.py`, `home.py`, `tasks_ui.py`, `voice_bar.py`, `export.py`, `__init__.py`
- **Zero functionality loss** — every feature from the monolith is preserved; all imports resolve cleanly
- **Launcher updated** — `launcher.py`, both installer scripts (Windows ISS + macOS build), CI workflow, test suite, and all documentation updated to reference the new entry point

### 💡 Thinking Model Support

Full support for reasoning models (DeepSeek-R1, Qwen3, QwQ, etc.) across local and cloud providers.

- **Reasoning token extraction** — `additional_kwargs["reasoning_content"]` is extracted from streaming chunks before content, surfacing the model's chain-of-thought in real time
- **`reasoning=True`** — all four `ChatOllama` instantiation sites now enable native reasoning mode
- **`<think>` tag stripping** — models that embed `<think>…</think>` blocks in content have them separated into thinking tokens and stripped from the visible response
- **Collapsible thinking bubble** — during streaming, thinking content displays live in italic at 55% opacity, then auto-collapses into a `💭 Thinking` expansion with `psychology` icon when the real response begins
- **Thinking persistence on thread reload** — `load_thread_messages()` now recovers reasoning content from both `additional_kwargs` and `<think>` tags in the LangGraph checkpoint; historical messages render a collapsed thinking expansion matching the live-streaming style

### ☁️ Cloud Model Expansion

- **ChatOpenRouter** — OpenRouter models now use `langchain-openrouter`'s dedicated `ChatOpenRouter` class instead of the generic `ChatOpenAI` wrapper, enabling proper provider-specific features
- **New dependency** — `langchain-openrouter` added to `requirements.txt`

### 📊 Data Analyst Skill

- **New bundled skill** — `bundled_skills/data_analyst/SKILL.md` (v1.1) — guides the agent through dataset analysis, statistical summaries, and insightful Plotly chart creation
- **10 bundled skills total** — Brain Dump, Daily Briefing, Data Analyst, Deep Research, Humanizer, Meeting Notes, Proactive Agent, Self-Reflection, Task Automation, Web Navigator

### 🔗 Rendering Fixes

- **URL auto-linking** — bare `https://` URLs in messages now automatically render as clickable links; a regex preprocessor safely skips URLs already inside markdown links, angle brackets, inline code, or fenced code blocks
- **YouTube embed fix** — `render_text_with_embeds()` rewritten to match the full `**[text](youtube_url)**` context, eliminating `**` and `)**` artifacts that appeared when YouTube links were wrapped in markdown bold/link syntax

### 📊 Chart Tool Fixes

- **Reliable chart rendering** — chart tool improvements for consistent Plotly chart creation and inline display

### 🔒 Privacy

- **User content removed from logs** — `send_message()` no longer logs `agent_input_preview` (the first 200 characters of the user's message); log now shows only file names and content lengths

### 📁 Housekeeping

- **`workflows.py` removed** — fully superseded by `tasks.py` since v3.5.0; dead code deleted
- **Version bump** — v3.8.0 → v3.9.0 across installers, CI, documentation, and landing page
- **Test suite** — all `app_nicegui` references updated to `app`

### 📁 Files Changed

| File | Change |
|------|--------|
| **`app.py`** | **Renamed** from `app_v2.py` — modular entry point, port 8080, title "Thoth" |
| **`ui/`** | **New** — 15-module UI package extracted from monolith |
| **`app_nicegui.py`** | **Deleted** — archived as `.bak` |
| **`workflows.py`** | **Deleted** — dead code, superseded by `tasks.py` |
| **`agent.py`** | Thinking/reasoning token extraction from `additional_kwargs["reasoning_content"]`; `<think>` tag separation |
| **`models.py`** | `reasoning=True` on all `ChatOllama` calls; `ChatOpenRouter` for OpenRouter cloud models |
| **`requirements.txt`** | Added `langchain-openrouter` |
| **`tools/chart_tool.py`** | Chart creation and rendering fixes |
| **`prompts.py`** | System prompt refinements |
| **`bundled_skills/data_analyst/`** | **New** — Data Analyst skill v1.1 |
| **`launcher.py`** | References updated `app_nicegui.py` → `app.py` |
| **`installer/thoth_setup.iss`** | Version 3.9.0; `app_nicegui.py` → `app.py`; added `ui\` package (15 files) |
| **`installer/build_mac_app.sh`** | Version 3.9.0; added `ui` to rsync; removed `app.py` from skip list |
| **`installer/build_installer.ps1`** | Version 3.9.0 |
| **`.github/workflows/release.yml`** | `DEFAULT_VERSION` → 3.9.0 |
| **`test_suite.py`** | 67× `app_nicegui` → `app`; docstring version v3.9.0 |
| **`README.md`** | Architecture diagram, module table, installer filenames updated; skills count 10; models.py description updated |
| **`docs/index.html`** | Download links v3.9.0; skills 9→10; new Thinking Models feature card; footer version |
| **`installer/README.md`** | Version reference updated |
| **`memory.py`**, **`tts.py`**, **`tasks.py`**, **`vision.py`** | Comment/docstring references updated |

---

## v3.8.0 — Bundled Skills, Memory Intelligence & Self-Contained Installers

Thoth ships with **9 bundled skills** — reusable instruction packs that shape how the agent thinks and responds. The memory system gets smarter with **auto-linking, FAISS fallback search, background orphan repair, and memory decay**. Token counting is now accurate via **tiktoken**, and the agent dynamically adjusts its tool set based on available context. Installers are now fully **self-contained** (no post-install downloads), and a new **CI/CD pipeline** automates builds, code signing, notarization, and GitHub Releases.

### 🧩 Bundled Skills Engine

New `skills.py` engine and `bundled_skills/` directory — a system for packaging and injecting domain-specific instructions into the agent's behavior.

- **SKILL.md format** — each skill is a Markdown file with YAML frontmatter (`display_name`, `icon`, `description`, `tools`, `tags`, `version`, `author`, `enabled_by_default`) followed by freeform instructions
- **9 bundled skills** — 🧠 Brain Dump, ☀️ Daily Briefing, 🔬 Deep Research, 🗣️ Humanizer, 📋 Meeting Notes, 🎯 Proactive Agent, 🪞 Self-Reflection, ⚙️ Task Automation, 🌐 Web Navigator
- **Two-tier discovery** — bundled skills ship read-only in `<app_root>/bundled_skills/`; user skills in `~/.thoth/skills/` override bundled skills by name
- **Prompt injection** — enabled skills have their instructions injected into the system prompt before every LLM call
- **Per-skill enable/disable** — toggle skills from Settings → Skills tab; config persisted in `~/.thoth/skills_config.json`
- **Tool-aware** — each skill declares the tools it uses (`tools` field in frontmatter)
- **In-app skill editor** — create and edit user skills from Settings → Skills with a visual form — name, icon, description, tools, and freeform instructions; no need to manually create `SKILL.md` files
- **Cache & reload** — skills are cached in memory after first load; `load_skills(force_refresh=True)` forces a re-scan

### 🧠 Memory Intelligence

Four improvements to the knowledge graph that make memory recall smarter and the graph healthier.

- **Auto-link on save** — when a new entity is saved, the engine automatically scans existing entities for potential relationships and creates links, building the knowledge graph organically without manual `link_memories` calls
- **FAISS fallback search** — if the primary semantic recall returns no results above the 0.80 similarity threshold, a broader relaxed search is attempted automatically; prevents empty recall on edge-case queries
- **Background orphan repair** — a periodic background process detects entities with zero relationships and attempts to link them to related entities, keeping the knowledge graph connected over time
- **Memory decay** — memories that haven't been recalled recently are gradually deprioritized in retrieval results, ensuring frequently relevant information surfaces first

### 📏 Accurate Token Counting & Dynamic Tool Budgets

Context window management is now more precise and adaptive.

- **tiktoken integration** — token counting uses OpenAI's `tiktoken` library (cl100k_base encoding) instead of character-based estimates; the live token counter and all trimming decisions are now accurate to the token
- **Dynamic tool budgets** — the agent automatically adjusts how many tools are exposed to the model based on available context headroom; when context usage is high, lower-priority tools are temporarily hidden to prevent the system prompt from crowding out conversation history
- **Cloud model context fix** — `contextvars.ContextVar` now correctly propagates model overrides through the full agent pipeline, fixing a bug where cloud model threads could miscalculate available context

### 📦 Self-Contained Installers

Both Windows and macOS installers now bundle all dependencies at build time — no post-install downloads.

- **Windows (`build_installer.ps1`)** — patches Python's `._pth` file, installs pip, and runs `pip install -r requirements.txt` into the bundled Python during the build step; `install_deps.bat` and `get-pip.py` removed from the installer
- **macOS (`build_mac_app.sh`)** — new self-contained build script using python-build-standalone; downloads a standalone Python, installs all pip deps, assembles a `.app` bundle with entitlements, code-signs, and creates a `.pkg` installer
- **Inno Setup (`thoth_setup.iss`)** — updated to include `bundled_skills/` and `workflows.py`; removed post-install dependency download steps

### 🔄 CI/CD Pipeline

New `.github/workflows/release.yml` — automated build, sign, notarize, and release.

- **Trigger** — tag push (`v*`) or manual `workflow_dispatch`
- **Test stage** — runs full test suite before building
- **Parallel builds** — Windows (Inno Setup) and macOS (build_mac_app.sh) build in parallel
- **macOS code signing** — signs the `.app` and `.pkg` with Apple Developer certificates (Application + Installer)
- **macOS notarization** — submits the `.pkg` to Apple for notarization and staples the ticket
- **GitHub Release** — creates a draft release with both platform installers attached
- **6 GitHub secrets** — `APPLE_CERTIFICATE_P12`, `APPLE_INSTALLER_P12`, `APPLE_CERT_PASSWORD`, `APPLE_ID`, `APPLE_TEAM_ID`, `APPLE_APP_PASSWORD`

### 🐛 Bug Fixes

- **Cloud model override propagation** — `contextvars.ContextVar` replaces thread-local storage for model overrides, fixing context window miscalculation in cloud model threads
- **User entity prompt** — memory extraction prompt updated to fix entity naming for the canonical "User" node
- **Memory content merge** — fixed a bug where merging duplicate entities could lose content from the richer entry

### 🌐 Per-Thread Browser Tabs & Background Browsing

Browser automation now works in background tasks. Each thread (interactive chat or scheduled task) gets its own isolated browser tab.

- **Per-thread tab isolation** — replaced the single shared page with a `_thread_pages` dict; each thread claims or creates its own tab; the agent never hijacks tabs belonging to other threads
- **Blank-page-only claiming** — only pages at `about:blank` or `chrome://newtab/` are eligible for claiming; pages with content from prior sessions are never auto-claimed
- **Background browsing** — removed `_block_if_background()` entirely; browser tools now work in background tasks through per-thread tab isolation
- **Browser crash recovery** — if the browser is closed externally, a `disconnected` handler detects it, clears stale state, and the next browser action automatically relaunches the session
- **Retry on close** — `_run_on_pw_thread()` catches "has been closed" errors, resets the session, and retries once
- **Tab cleanup on task completion** — `run_task_background` finally block calls `kill_session(thread_id)` to close the task's tab
- **Screenshot thread-awareness** — `take_screenshot(thread_id)` uses a new `get_page_for_screenshot()` that never creates tabs or steals focus from other threads

### 📊 Monitoring / Polling Tasks

New task pattern for monitoring conditions and self-disabling when met.

- **`{{task_id}}` template variable** — `expand_template_vars()` now supports `{{task_id}}`; lets prompts reference their own task for self-management
- **System prompt triage** — 4-line monitoring hint helps the agent distinguish "check X and notify me when Y" (monitoring task) from simple reminders
- **SKILL.md guidance** — Task Automation skill gained items 17–21: interval schedules, conditional prompts, persistent threads, polling template, self-disable vs self-delete

### 🔴 Error Notification Improvements

API errors are now visible, persistent, and survive thread refresh.

- **Red persistent toast** — `notify()` gained a `toast_type` parameter; API errors fire `toast_type="negative"` → red banner, no auto-dismiss, close button
- **Error persistence in checkpoint** — error messages are written to the LangGraph checkpoint via `update_state()` so they appear when the thread is refreshed or revisited
- **Content normalization** — `_normalise_content()` handles gpt-5.4 list-type `AIMessage.content` in streaming and memory extraction

### 🛡️ Agent Robustness

- **Recursion limits** — raised from 25 to 50 (interactive) / 100 (background tasks); wind-down warning injected at 75% asking the model to wrap up; 4× repeated tool-call loop detection
- **Thread rendering fix** — `load_thread_messages()` now handles interrupted tool-call loops (orphaned `ToolMessage` without matching `AIMessage`)

### 🧪 Tests

- **842 PASS**, 0 FAIL, 2 WARN (up from 841 in v3.8.0 baseline)
- New: per-thread tab isolation test (19g), `{{task_id}}` expansion test (24j2)
- Updated: `kill_session` assertion (19e), security audit assertion (32g)
- Removed: `_block_if_background` test (replaced by per-thread tabs)
- Context-size-aware browser snapshot test scaling

### 📁 Files Changed

| File | Change |
|------|--------|
| **`skills.py`** | **New** — skills engine: YAML frontmatter parsing, bundled + user skill discovery, enable/disable config, prompt building, caching |
| **`bundled_skills/`** | **New** — 9 skill directories, each with `SKILL.md` (Brain Dump, Daily Briefing, Deep Research, Humanizer, Meeting Notes, Proactive Agent, Self-Reflection, Task Automation, Web Navigator) |
| **`agent.py`** | Dynamic tool budgets based on context headroom; tiktoken-based token counting; `contextvars.ContextVar` for model override propagation; skills prompt injection in pre-model hook; content normalization for list-type `AIMessage.content`; API error surfacing with `toast_type="negative"`; recursion limits 50/100 with wind-down and loop detection |
| **`app_nicegui.py`** | Thread rendering fix for interrupted tool loops; error persistence to LangGraph checkpoint via `update_state()`; red persistent error toasts; screenshot passes `thread_id`; `AIMessage` import |
| **`notifications.py`** | `toast_type` parameter on `notify()` (default `"positive"`); toast queue carries `toast_type`; `drain_toasts()` returns dicts with type |
| **`tools/browser_tool.py`** | Per-thread tab isolation (`_thread_pages` dict, `_BLANK_URLS` claiming filter); `get_page_for_screenshot()`; `release_thread()`; crash recovery (`_on_close` handler, retry logic); removed `_block_if_background()`; all 7 actions accept `thread_id` |
| **`tasks.py`** | `{{task_id}}` in `expand_template_vars()`; browser tab cleanup in finally block |
| **`tools/task_tool.py`** | `_TaskCreateInput.prompts` description mentions `{{task_id}}` |
| **`prompts.py`** | 4-line monitoring/polling triage hint; `{{task_id}}` in template variables list |
| **`bundled_skills/task_automation/SKILL.md`** | Monitoring / Polling section (items 17–21) |
| **`memory_extraction.py`** | Content normalization for list-type `AIMessage.content`; user entity prompt fix; content merge bug fix |
| **`knowledge_graph.py`** | Auto-link on save; FAISS fallback search with relaxed threshold; background orphan repair; memory decay scoring |
| **`models.py`** | `contextvars.ContextVar` for cloud model override |
| **`installer/build_installer.ps1`** | Pre-installs pip deps at build time; patches `._pth` file |
| **`installer/build_mac_app.sh`** | **New** — self-contained macOS build with python-build-standalone, code signing, `.pkg` creation |
| **`installer/entitlements.plist`** | **New** — macOS hardened runtime entitlements |
| **`installer/thoth_setup.iss`** | Removed post-install downloads; added `bundled_skills/` and `workflows.py` |
| **`.github/workflows/release.yml`** | **New** — CI/CD: test → build → sign → notarize → GitHub Release |
| **`.gitignore`** | Added `installer/apple_signing/` |
| **`test_suite.py`** | ~101 new tests across skills, memory intelligence, tool budgets, tiktoken, per-thread tabs, `{{task_id}}`, error persistence |
| **`requirements.txt`** | Added `tiktoken` |
| **`README.md`** | Added Skills section, updated Memory/Agent/Architecture docs, browser per-thread tabs, monitoring/polling tasks, error notification improvements, updated safety section, test count badge |

---

## v3.7.0 — Cloud-Primary Mode, Per-Thread Model Switching & Task Stop

Thoth now works **without Ollama**. Connect your OpenAI or OpenRouter API key and use cloud models (GPT-4o, Claude, Gemini, etc.) as your default — or mix cloud and local models across different conversations. A new **per-thread model picker** lets you switch models mid-conversation, and a **task stop** feature lets you cancel running tasks at any point.

### ☁️ Cloud-Primary Mode

New `models.py` cloud engine — Thoth can now run entirely on cloud LLMs with no local Ollama dependency.

- **Dual-provider support** — connect OpenAI (direct API) and/or OpenRouter (100+ models from all major providers); keys stored in `api_keys.json` and managed via Settings → Cloud
- **Setup wizard** — fresh installs present two paths: **🖥️ Local (Ollama)** or **☁️ Cloud (API key)**; cloud path validates keys, fetches available models, and lets you pick a default — no Ollama needed
- **Starred models** — star your favorite cloud models in Settings → Cloud; starred models appear in the chat header model picker alongside local models
- **Cloud-first startup** — when the default model is cloud, Thoth skips Ollama auto-start entirely; no "Ollama not found" warnings on machines without it
- **Context-size catalog** — OpenRouter model metadata is cached locally; for OpenAI models (which don't expose context length), a built-in heuristic table covers GPT-4o/4.1/4.5/5, o1/o3/o4, Claude 2–4, and Gemini 2–3 families
- **Cloud vision detection** — cloud models with vision capability (e.g. `gpt-4o`, `claude-3.5-sonnet`) are auto-detected from provider metadata; the vision tool works seamlessly with cloud models
- **Privacy controls** — Settings → Cloud includes toggles for auto-recall, memory extraction, and conversation history; memory extraction defaults to OFF for cloud threads

### 🔀 Per-Thread Model Switching

Every conversation can now use a different model — cloud or local.

- **Chat header model picker** — dropdown in the chat header shows: "Default (current model)" + starred cloud models + local Ollama models; selecting a model sets the override for that thread only
- **Thread-level persistence** — `model_override` column added to `thread_meta` (auto-migrated); overrides survive app restarts
- **Cloud warning banner** — when a thread uses a cloud model, a colored banner shows: "☁️ Using gpt-4o via OpenAI — data is sent to the cloud"
- **Sidebar icons** — threads show ☁️ (cyan) for cloud models, 🖥️ (grey) for local models
- **Reset to default** — selecting "Default" in the picker clears the override; thread reverts to the app-wide default model
- **Summarization uses override** — context compression uses the thread's override model, not the global default
- **Telegram /model command** — `/model` lists available models; `/model gpt-4o` switches; `/model default` resets; invalid model names show an error with available options

### ⏹️ Task Stop / Cancel

Running tasks can now be stopped from the UI at any point during execution.

- **Node-level cancellation** — when a task has a `stop_event`, `invoke_agent()` uses `agent.stream(stream_mode="updates")` instead of `agent.invoke()`, checking the stop event between every LangGraph node; tasks stop between steps, not mid-LLM-call
- **`TaskStoppedError`** — new exception raised when a stop is detected; caught by the task runner for clean shutdown
- **`stop_task(thread_id)`** — signals the stop event for a running task; returns `True` if found
- **Three stop buttons** — red stop button in: (1) chat header when viewing a running task's thread, (2) Activity tab "Running Now" section per task, (3) task card (replaces the play button while running)
- **Stopped state** — stopped tasks are recorded as status "stopped" in run history; thread is renamed with "(stopped)"; orange `stop_circle` icon in Recent Runs; notification sent; delivery and auto-delete are skipped
- **Delete stops task** — deleting a thread while a task is running now signals `stop_task()` first; thread stays deleted (no ghost re-creation)
- **Thread existence guard** — task completion/stop handlers check if the thread still exists before renaming, preventing `INSERT ON CONFLICT` from re-creating deleted threads
- **Orphaned tool-call repair** — if stopped mid-tool-call, orphaned tool calls are auto-repaired before the thread is finalized
- **Backward compatible** — when `stop_event` is `None` (chat, Telegram, CLI), `invoke_agent()` uses the original `agent.invoke()` path unchanged

### 🔧 Displaced Tool-Call Repair

New repair logic in `invoke_agent()` fixes a class of LangGraph checkpoint corruption bugs.

- **Problem** — `trim_messages` or checkpoint corruption can displace `ToolMessage` responses away from their parent `AIMessage` with `tool_calls`, violating OpenAI's strict ordering requirement (tool_calls must be immediately followed by their ToolMessages)
- **Fix** — after trimming, a scan detects AIMessages whose tool_calls are not immediately followed by matching ToolMessages; stubs are injected in the correct position and displaced originals are removed
- **Auto-retry on orphan errors** — both `invoke_agent()` and `_stream_graph()` catch "tool_call without response" errors, run `repair_orphaned_tool_calls()`, and retry once automatically

### ⚡ FAISS Rebuild Optimization

Reduced redundant FAISS index rebuilds during memory extraction.

- **Before** — `_dedup_and_save()` called `rebuild_index()` at the end of each thread's extraction; processing 4 threads meant 4 full FAISS rebuilds (re-embedding all entities each time)
- **After** — `rebuild_index()` moved to `run_extraction()`, called once after all threads are processed; per-entity upserts are still suppressed via `_skip_reindex` during batch processing
- **Incremental upsert** — new `_upsert_index()` in `knowledge_graph.py` adds/updates a single entity vector without rebuilding the entire index; used for individual memory saves outside of batch extraction

### 🐛 Bug Fixes

- **Scheduled tasks missing thread** — `_on_task_fire()` now calls `_save_thread_meta()` and `_set_thread_model_override()` before `run_task_background()`, matching the manual-run handler; previously scheduled tasks never created a `thread_meta` row, so threads never appeared in the sidebar and the completion handler's `_thread_exists()` guard silently skipped the final save
- **Telegram displaced tool_call** — Telegram channel now propagates `model_override` from thread config to the LangGraph configurable, fixing "tool_call without response" errors when using cloud models via Telegram
- **Memory system concurrent access** — additional `threading.Lock()` protection around FAISS operations during incremental upserts
- **Email channel import** — fixed minor import path issue in `channels/email.py`
- **Conversation search tool** — minor fix for result formatting
- **Voice module** — minor compatibility fix

### 🧪 Tests

- **745 PASS**, 0 FAIL, 2 WARN (up from 676 in v3.6.0)
- New test sections: Cloud model engine (model detection, provider routing, context heuristics, starred models, vision detection)
- New test sections: Per-thread model override (DB migration, override persistence, picker logic, cloud banner, sidebar icons)
- New test sections: Task stop (TaskStoppedError, stop_event propagation, stop_task(), get_running_task_thread(), stopped state handling, thread existence guard, delete-while-running)
- New test sections: Displaced tool-call repair (stub injection, displaced ToolMessage removal, ordering validation)
- New test sections: FAISS incremental upsert, rebuild optimization
- Extended integration tests for cloud model routing and Telegram /model command

### 📁 Files Changed

| File | Change |
|------|--------|
| **`models.py`** | **Major** — cloud model engine: dual-provider support (OpenAI + OpenRouter), model fetching/caching, starred models, context-size catalog + heuristics, cloud vision detection, `get_llm_for()` / `_get_cloud_llm()` / `is_cloud_model()` / `get_cloud_provider()` |
| **`agent.py`** | **Major** — `TaskStoppedError` exception; `invoke_agent()` rewritten with `stop_event` param and node-level streaming path; displaced tool-call repair after `trim_messages`; auto-retry on orphan errors in both `invoke_agent()` and `_stream_graph()`; cloud model override support in agent/summarizer |
| **`tasks.py`** | **Major** — `stop_task()`, `get_running_task_thread()`, `stop_event` in `_active_runs`, `TaskStoppedError` handling, `_thread_exists()` guard on thread rename, stopped state (status, naming, notification, skip delivery); `_on_task_fire()` now saves thread meta + model override before launching background run |
| **`app_nicegui.py`** | **Major** — cloud setup wizard, Settings → Cloud tab, chat header model picker, cloud warning banner, sidebar cloud/local icons; task stop buttons (3 locations), `stop_task()` in delete handlers, delayed refresh timer; privacy toggles |
| **`threads.py`** | `model_override` column with auto-migration; `_get_thread_model_override()` / `_set_thread_model_override()` |
| **`api_keys.py`** | OpenAI + OpenRouter key definitions; `cloud_config.json` management (starred models, privacy toggles) |
| **`channels/telegram.py`** | `/model` command (list, set, reset); model override propagation to LangGraph config |
| **`memory_extraction.py`** | FAISS rebuild moved from per-thread `_dedup_and_save()` to single call in `run_extraction()` |
| **`knowledge_graph.py`** | `_upsert_index()` for incremental FAISS updates; additional thread-safety |
| **`vision.py`** | Cloud vision model compatibility |
| **`test_suite.py`** | ~67 new tests across cloud, model switching, task stop, tool-call repair, FAISS optimization |
| **`requirements.txt`** | Added `openai` |
| **`installer/*`** | Version bump to 3.7.0; cloud-aware launcher (skip Ollama warning when cloud default) |
| **`.github/workflows/ci.yml`** | CI updates for cloud test coverage |
| **`.gitignore`** | New ignore patterns |

---

## v3.6.0 — Knowledge Graph, Memory Visualization & Triple Extraction

Thoth now builds a **personal knowledge graph** from your conversations — a connected web of people, places, facts, and their relationships. Memories are no longer isolated records: they are linked entities that the agent can traverse, explore, and reason about. A new interactive **Memory tab** visualizes the graph in real time, and the extraction pipeline now produces structured triples (entity + relation + entity) instead of flat facts.

### 🕸️ Knowledge Graph Engine

New `knowledge_graph.py` — the foundation for all memory storage, replacing the standalone SQLite + FAISS implementation that lived in `memory.py`.

- **Entity-relation model** — every memory is now an entity with a type, subject, description, aliases, tags, and structured properties; entities are connected by typed, directional relations (e.g. `Dad --[father_of]--> User`, `User --[lives_in]--> London`)
- **Triple storage** — SQLite `entities` + `relations` tables with full CRUD; WAL mode for concurrent reads; cascade delete removes orphaned relations when an entity is deleted
- **NetworkX in-memory graph** — a `DiGraph` mirror of the database, rebuilt on startup, used for all traversals and pathfinding; updated atomically on every write
- **FAISS vector index** — unchanged Qwen3-Embedding-0.6B embeddings for semantic similarity; now indexes entity descriptions from the graph layer
- **Alias resolution** — entities can have comma-separated aliases (e.g. "Mom, Mother, Mama"); `find_by_subject()` checks both the `subject` column and the `aliases` column via normalized substring matching, preventing duplicates across names
- **Graph-enhanced recall** — `graph_enhanced_recall(query, top_k, threshold, hops)` first retrieves semantically similar entities via FAISS, then expands N hops in the NetworkX graph to include connected neighbors; the agent sees both the entity and the relationships that connect it
- **Backward-compatible wrapper** — `memory.py` is now a thin delegation layer (~80 lines) that maps legacy column names (`category` to `entity_type`, `content` to `description`) so all existing callers (agent, tools, extraction, UI) work without changes
- **Graph statistics** — `get_graph_stats()` returns entity count, relation count, connected components, and category breakdown for the Settings panel and Memory tab

### 🗺️ Interactive Memory Visualization

A new **Memory tab** on the home screen renders the knowledge graph as an interactive network diagram using vis-network.

- **vis-network integration** — bundled `vis-network.min.js` (9.1.9), served as a static file; renders a force-directed physics simulation in a full-height dark canvas
- **Color-coded entity types** — each category (person, place, fact, preference, event, project) has a distinct color; relation edges show their type as a label
- **Search bar** — live client-side filtering; type a name and the graph highlights matching nodes and fades everything else
- **Entity-type filter buttons** — toggle visibility of entire categories (e.g. show only people and places); buttons are generated dynamically from the data
- **Full map / ego-graph toggle** — switch between the complete graph and a focused 2-hop neighborhood around a selected node
- **Clickable detail card** — clicking a node shows a floating card with the entity's type, description, aliases, tags, source, and a list of all its relationships
- **Fit-to-view button** — resets the camera to fit all visible nodes
- **Live refresh** — graph data is reloaded from the database every time you switch to the Memory tab, so newly extracted entities appear immediately
- **Stats bar** — shows total memories and connections at the top of the panel; expanded stats in Settings show connected components and category breakdown

### 🔗 Memory Tool: Link & Explore

Two new sub-tools on the Memory tool give the agent direct access to the knowledge graph:

- **`link_memories`** — create a typed relationship between any two entities by ID; the agent can say *"Link Mom to Mom's Birthday Party with relation has_event"*; validates both entities exist and returns a confirmation with the relation details
- **`explore_connections`** — traverse the graph outward from an entity; returns all neighbors up to N hops with their relationship types and details; useful for questions like *"Tell me about my family"* or *"What do you know about my work?"*; capped at 3 hops to prevent excessive traversal

### 🧬 Triple-Based Extraction Pipeline

The background extraction pipeline now produces structured triples instead of flat entity records.

- **Entity + Relation extraction** — the LLM prompt now asks for two types of objects: entities (category/subject/content/aliases) and relations (relation_type/source_subject/target_subject/confidence); a worked example in the prompt guides the model
- **"User" entity convention** — the user is always represented by the entity with subject "User"; when the user says *"My name is Alex"*, extraction creates an alias on the User entity rather than a separate "Alex" entity; all user-facing relations use "User" as the source or target
- **Relation type taxonomy** — the prompt includes 30+ suggested relation types across family, social, location, work, preference, and temporal categories, encouraging consistent labeling
- **Two-pass dedup** — Pass 1 saves/updates entities while building a `subject-to-id` map (pre-populated with the User entity), with alias merging; Pass 2 resolves relation subjects to entity IDs and creates relations in the graph
- **Cross-category dedup** — `find_by_subject(None, subject)` searches across all categories, so a "Dad" stored as `person` won't be duplicated when extraction classifies a related fact as `event`
- **Alias-as-list fix** — handles LLMs that return aliases as a JSON array instead of a comma-separated string

### 🔄 Agent Recall Upgrade

Auto-recall now uses the knowledge graph instead of flat semantic search.

- **Graph-enhanced auto-recall** — before every LLM call, the agent retrieves relevant entities via `graph_enhanced_recall()` with 1-hop expansion, so related entities are surfaced alongside direct matches
- **Relation context in recalled memories** — recalled memories now include their graph connections (e.g. "connected via: Dad --> father_of --> User"), giving the agent richer context for answering relational questions
- **System prompt update** — new BUILDING CONNECTIONS and EXPLORING CONNECTIONS sections guide the agent on when to use `link_memories` and `explore_connections`

### 🐛 Bug Fixes

- **Aliases-as-list crash** — fixed `AttributeError` when the extraction LLM returned aliases as a JSON array instead of a comma-separated string
- **Extraction relation resolution** — relations with unresolvable subjects (no matching entity in the DB or current batch) are silently skipped instead of crashing
- **Memory visualization toolbar reliability** — fixed intermittent loss of filter buttons and broken Fit button on the Memory tab; root cause was `ui.add_body_html()` accumulating persistent `<script>` tags on every panel rebuild, causing racing IIFE closures with stale data; replaced with `ui.run_javascript()` (no persistent tags), added teardown that destroys the old vis.Network and cancels stale boot timers, moved vis-network library load to `<head>` (once per page), and made `thothGraphRedraw` perform a full reinit (filter pills + event handlers + network) instead of just re-creating the network
- **Email channel feedback loop** — sent replies weren't marked as read, so the Email channel re-processed its own outbound messages in an infinite loop; fixed by calling `_mark_as_read(service, sent_id)` after both `_send_reply()` and `_send_reply_and_get_id()`
- **macOS MPS/FAISS crash** — `HuggingFaceEmbeddings` defaulted to MPS on Apple Silicon, causing dtype mismatches when FAISS (CPU-only) consumed the tensors; fixed by forcing `model_kwargs={"device": "cpu"}` in `documents.py`
- **FAISS concurrent-access crash** — concurrent calls to `rebuild_index()` and `semantic_search()` could corrupt the in-memory FAISS index; fixed by adding a `threading.Lock()` around all FAISS read/write operations in `knowledge_graph.py`
- **Conversation export 0-byte files on Windows** — thread names containing colons (from timestamps like `02:20 AM`) caused NTFS Alternate Data Streams instead of normal files; exports appeared as 0-byte files with no extension; fixed by sanitizing `\ / : * ? " < > |` from export filenames before writing

### 🚀 Out-of-Box Tool Defaults

Three tools that previously required manual setup are now **enabled by default** on fresh installs, with sensible defaults that work immediately.

- **Filesystem** — enabled by default; workspace auto-defaults to `~/Documents/Thoth` (created on first use); `move_file` added to default operations (protected by interrupt gate — user must approve before execution); `file_delete` still requires opt-in
- **Shell** — enabled by default; already has 3-tier safety (safe commands auto-execute, moderate commands require user approval via interrupt, dangerous commands are blocked outright)
- **Browser** — enabled by default; lazy-launched on first use (no overhead if unused); uses system Chrome/Edge if available, falls back to Playwright's bundled Chromium

### 📬 Telegram Tool & File Pipeline

New **Telegram tool** (`tools/telegram_tool.py`) — the agent can now send messages, photos, and documents to any Telegram chat via the configured bot.

- **3 sub-tools** — `send_telegram_message`, `send_telegram_photo`, `send_telegram_document`; all accept a `chat_id` parameter (defaults to the configured channel)
- **File path resolution** — workspace-relative paths are automatically resolved to absolute paths before sending; works for both Telegram and Gmail attachments
- **Chart PNG export** — `save_to_file` parameter on the Chart tool lets the agent save charts as PNG files (via kaleido) for attaching to messages or emails
- **PDF export** — new `export_to_pdf` operation on the Filesystem tool creates PDF reports from text content (via fpdf2)
- **Gmail attachments** — `send_gmail_message` and `create_gmail_draft` now accept an `attachments` list; files are MIME-encoded and attached via `_build_mime_message()`; missing files are silently skipped with a warning in the message body

### 📨 Channel Resilience & Interrupt Handling

Both the Telegram and Email channels now handle interrupts (destructive action approvals) robustly, with matching logic across both adapters.

- **List-of-dicts interrupt data** — `_format_interrupt()` handles both single interrupt dicts and lists of dicts (produced by multi-step tool chains); extracts the description from each item
- **Interrupt ID propagation** — `_extract_interrupt_ids()` pulls tool-call IDs from interrupt data for correct LangGraph `resume()` targeting; both `_resume_agent_sync()` implementations pass `interrupt_ids` to avoid replaying stale interrupts
- **Corrupt thread recovery** — both channels detect corrupt checkpoints (orphaned tool calls without results) via `_is_corrupt_thread_error()` pattern matching; users receive a friendly message asking them to start a new thread instead of a raw traceback
- **HTML formatting** — Telegram channel formats agent responses as HTML (`parse_mode="HTML"`) with proper escaping for special characters
- **Email sender filter** — the Email channel only processes messages from the authenticated user's own address (`from:{my_email}` in the Gmail query), preventing unauthorized triggering

### 🔒 Task-Scoped Background Permissions

Background tasks now support fine-grained permission controls for operations that would normally require interactive approval.

- **Tiered tool filtering** — background tasks no longer blanket-strip all destructive tools; instead, a tiered system applies:
  - **Always allowed in background**: `workspace_move_file`, `move_calendar_event`, `send_gmail_message` (low-risk or guarded at runtime)
  - **Allowed with runtime guard**: `run_command` (shell) checks against a per-task command prefix allowlist; `send_gmail_message` checks against a per-task recipient allowlist
  - **Always blocked in background**: `workspace_file_delete`, `delete_calendar_event`, `delete_memory`, `tracker_delete`, `task_delete` (irreversible)
- **Per-task allowlists** — two new fields on each task: `allowed_commands` (shell command prefixes) and `allowed_recipients` (email addresses); stored as JSON arrays in `tasks.db`
- **Shell tool runtime guard** — in background mode, commands classified as `needs_approval` are checked against `allowed_commands` (case-insensitive prefix match); blocked patterns (e.g. `rm -rf`) are still rejected before the allowlist check; safe commands (e.g. `dir`, `echo`) always execute
- **Gmail tool runtime guard** — in background mode, all recipients (to/cc/bcc) are validated against `allowed_recipients` (case-insensitive); any disallowed recipient blocks the send
- **UI configuration** — the task editor has a new "🔒 Background permissions (optional)" expandable section with two textareas (one-per-line entry); if the allowlist is blank and the task needs the operation, it fails with a user-friendly error directing the user to configure permissions in the task editor
- **No LLM awareness required** — the agent writes prompts naturally; the permission system operates transparently at the tool execution layer

### 🛡️ Security: ContextVar Background Flag

Fixed a critical security issue where the background-mode flag did not propagate to LangGraph executor threads.

- **Bug**: `threading.local()` was used for `_tlocal.background_workflow`, but LangGraph runs tool functions in separate executor threads where `threading.local()` values are not inherited — so `is_background_workflow()` always returned `False` in tool execution, bypassing background safety gates
- **Fix**: Replaced with `ContextVar` (`_background_workflow_var`), which correctly propagates to child threads via Python's `contextvars` module; updated all 6 references across `agent.py`, `tasks.py`, and `workflows.py`
- **Impact**: Shell tool and Gmail tool background guards now work correctly; `_wrap_with_interrupt_gate()` properly detects background mode in executor threads

### 🧪 Tests

- **676 PASS**, 0 FAIL, 2 WARN (up from 408 in v3.5.0)
- 3 new offline test sections: Knowledge Graph core (section 26, 55 tests), Graph Visualization (section 27, 28 tests — includes 7 visualization reliability regression tests), Triple Extraction (section 28, 18 tests)
- Section 30: File & Messaging Pipeline (30 tests) — Telegram tool, file resolution, chart PNG export, PDF export, Gmail attachments, channel interrupt handling, corrupt thread recovery
- Section 31: Task-scoped background permissions (15 tests) — allowlist columns, ContextVar propagation, shell prefix matching, Gmail recipient checks, UI permission fields
- Section 32: Security audit (12 tests) — ContextVar usage verification, background flag propagation, interactive channel safety, blocked pattern enforcement
- Section 33: Tool default configuration (8 tests) — filesystem/shell/browser enabled by default, default workspace auto-creation, DEFAULT_OPERATIONS validation, interrupt gate coverage
- Section 34: Export filename sanitization (8 tests) — colon replacement, emoji preservation, all illegal-char removal, pathlib suffix correctness, edge cases
- New `integration_tests.py` — 15-section integration test suite (~122 tests) that runs against a live Ollama instance; covers agent routing, memory CRUD, knowledge graph relations, extraction pipeline, task engine, TTS, tool functions, edge cases, extended tool sub-tools (shell classify, filesystem sandbox, chart pipeline, PDF export), channel utilities (Telegram message splitting & HTML formatting), background permissions & ContextVars, bug-fix verifications, and tool default validations; supports `--fast` (skip LLM tests) and `--section N` (run one section)

### 📁 Files Changed

| File | Change |
|------|--------|
| **`knowledge_graph.py`** | **New** — entity-relation graph engine with SQLite + NetworkX + FAISS; `threading.Lock()` around FAISS operations for thread safety |
| **`static/vis-network.min.js`** | **New** — bundled vis-network 9.1.9 for graph visualization |
| **`integration_tests.py`** | **New** — 15-section live integration test suite (~122 tests) |
| **`tools/telegram_tool.py`** | **New** — Telegram messaging tool with 3 sub-tools (send message, photo, document) |
| **`memory.py`** | Refactored from ~530 lines of standalone SQLite+FAISS to ~80-line wrapper delegating to `knowledge_graph.py`; all public signatures unchanged |
| **`agent.py`** | Auto-recall switched to `graph_enhanced_recall()` with 1-hop expansion; tiered background tool filtering with `_ALWAYS_ALLOWED_BG` set; `_background_workflow_var` ContextVar replaces `threading.local()`; interrupt gate reads ContextVar in executor threads |
| **`tools/memory_tool.py`** | 2 new sub-tools: `link_memories` and `explore_connections`; imports `knowledge_graph` |
| **`tools/shell_tool.py`** | Background mode: runtime allowlist check against `_task_allowed_commands_var` for `needs_approval` commands; blocked patterns still enforced first; enabled by default |
| **`tools/gmail_tool.py`** | `send_gmail_message` / `create_gmail_draft`: `attachments` parameter with MIME encoding; background mode: recipient allowlist check against `_task_allowed_recipients_var` |
| **`tools/chart_tool.py`** | `save_to_file` parameter on `_create_chart` for PNG export via kaleido |
| **`tools/filesystem_tool.py`** | New `export_to_pdf` operation (via fpdf2); enabled by default with auto-workspace (`~/Documents/Thoth`); `move_file` added to default operations |
| **`channels/telegram.py`** | List-of-dicts interrupt handling; corrupt thread recovery; HTML formatting; interrupt ID propagation |
| **`channels/email.py`** | List-of-dicts interrupt handling; corrupt thread recovery; interrupt ID propagation; sender-only filter; feedback-loop fix (`_mark_as_read` on sent replies) |
| **`prompts.py`** | System prompt: BUILDING CONNECTIONS + EXPLORING CONNECTIONS sections; BACKGROUND TASK PERMISSIONS note. Extraction prompt: rewritten for triple extraction with User entity convention, relation taxonomy, and worked example |
| **`memory_extraction.py`** | Two-pass pipeline (entities then relations); alias merging; `subject-to-id` map with User pre-population; aliases-as-list fix |
| **`tasks.py`** | `allowed_commands` and `allowed_recipients` columns with DB migration; `run_task_background` sets ContextVars; `_background_workflow_var.set(True)` |
| **`workflows.py`** | `_background_workflow_var.set(True)` (ContextVar migration) |
| **`app_nicegui.py`** | Memory tab with vis-network graph visualization; task editor "🔒 Background permissions" section with allowlist textareas; visualization toolbar reliability fix; export filename sanitization (`_safe_filename`) for Windows NTFS compatibility |
| **`tools/browser_tool.py`** | Enabled by default |
| **`documents.py`** | Forced `model_kwargs={"device": "cpu"}` on `HuggingFaceEmbeddings` to prevent MPS/FAISS crash on Apple Silicon |
| **`requirements.txt`** | Added `networkx`, `fpdf2` |
| **`test_suite.py`** | 8 new sections (26-28, 30-34), ~238 new test assertions |
| **`.gitignore`** | Added `_*.py` and `seed_knowledge_graph.py` |

---

## v3.5.0 — Task Engine, Channel Delivery & Configurable Compression

Complete rewrite of the automation engine — workflows and timers are replaced by a unified **Task Engine** with APScheduler, 7 schedule types, per-task model override, channel delivery (Telegram / Email), persistent run history, a redesigned home screen dashboard, and configurable retrieval compression.

### ⚡ Task Engine (replaces Workflows + Timer)

The old `workflows.py` + `timer_tool.py` are replaced by a single `tasks.py` module backed by APScheduler.

- **7 schedule types** — `daily`, `weekly`, `weekdays`, `weekends`, `interval` (minutes), `cron` (full cron expression), `delay_minutes` (one-shot quick timer with notify-only)
- **SQLite persistence** — `tasks.db` with `tasks` + `task_runs` tables; all schedule formats, delivery config, and model override stored per task
- **Auto-migration** — on first launch, existing `workflows.db` entries are migrated to `tasks.db` automatically; old daily/weekly schedules map to the new types
- **APScheduler integration** — tasks are registered as APScheduler jobs on startup; fire times, pause/resume, and next-run queries come from the scheduler directly
- **Per-task model override** — each task can specify a different LLM; the engine loads the override model, runs the task, then restores the default; retry fallback if the override model fails (HTTP 500)
- **Template variables** — `{{date}}`, `{{day}}`, `{{time}}`, `{{month}}`, `{{year}}` expanded at runtime in prompt steps
- **5 default templates** — Daily Briefing, Research Summary, Email Digest, Weekly Review, and Quick Reminder (new)
- **Run history persistence** — `task_runs` rows survive task deletion (no FK cascade); `get_recent_runs()` uses LEFT JOIN + COALESCE so history displays even after the parent task is removed
- **Status tracking** — each run records `status` (`completed` / `failed` / `completed_delivery_failed`), `status_message`, `task_name`, and `task_icon` columns

### 📋 Task Tool (replaces Timer Tool)

New `tools/task_tool.py` with 5 sub-tools (up from 3 in the old timer):

- `task_create` — create a scheduled task with any of the 7 trigger types
- `task_list` — list all tasks with next fire times
- `task_update` — update task name, prompts, schedule, delivery, or model override
- `task_run_now` — execute a task immediately
- `task_delete` — delete a task (requires user confirmation via interrupt gate)

### 📡 Channel Delivery

Tasks can now deliver their output to a messaging channel after execution.

- **`delivery_channel`** + **`delivery_target`** fields on each task — supports `telegram` (chat ID) and `email` (address + subject)
- **`_validate_delivery()`** — pre-flight check ensures the channel is configured and reachable before the task runs
- **`_deliver_to_channel()`** — sends the task's last LLM response to the configured channel; returns `(status, message)` tuple
- **`completed_delivery_failed`** status — task succeeds but delivery fails (channel error, empty response, etc.)
- **Telegram `send_outbound(chat_id, text)`** — new method on the Telegram channel; captures the bot event loop; RuntimeError guard for missing loop
- **Email `send_outbound(to, subject, body)`** — new method on the Email channel; sends via Gmail OAuth

### 🏠 Dashboard Redesign

- **Tabbed home screen** — two tabs: **⚡ Tasks** (task tiles with edit/run/delete) and **📋 Activity** (monitoring panel)
- **Task Edit dialog** — inline editor for name, icon, prompts, schedule, delivery channel, and model override
- **Activity panel** — 5 sections: Running Now (progress + spinner), Upcoming (next fire times from APScheduler), Recent Runs (last 10 with ✅/❌/⏳ icons), Memory Extraction status, Channel status (🟢/🔴)
- **Settings Workflows tab removed** — 12 → 11 settings tabs; task management moved to the home screen
- **Wider layout** — `max-w-5xl` → `max-w-7xl` for better use of wide screens

### 🔍 Configurable Retrieval Compression

Retrieval-based tools (Documents, Wikipedia, Arxiv, Web Search) now support 3 compression modes, selectable from Settings → Search:

- **Smart** (default) — `EmbeddingsFilter` with cosine similarity threshold 0.5; fast, no extra LLM call; preserves source metadata and citations
- **Deep** — `LLMChainExtractor`; sends each retrieved document through the LLM for precise extraction; slower but highest relevance
- **Off** — no compression; returns raw retrieved chunks as-is

Global config stored in `tools_config.json` under the `"global"` key via `registry.get_global_config()` / `set_global_config()`.

### 🐛 Bug Fixes

- **Model override 500 errors** — retry fallback when per-task model fails to load
- **Context size cap** — `get_llm_for()` uses `min(model_max, user_setting)` to prevent context overflows
- **Model swap during override tasks** — `_model_override_var` ContextVar propagates override model name to `_get_compressor()` and `_do_summarize()`, preventing GPU model eviction
- **Delivery content bug** — `invoke_agent()` returns `str`, not `dict`; fixed `isinstance(result, dict)` check that was always False
- **Empty delivery** — tasks now deliver even when `last_response` is empty (falls back to status message)
- **Telegram error propagation** — `send_outbound` now properly raises on failure instead of silently swallowing errors
- **Email error propagation** — same fix for the Email channel

### 🧪 Tests

- **408 PASS**, 0 FAIL, 2 WARN (up from 322)
- 4 new test sections: Task Tool (§21, 11 tests), Activity Tab (§22, 10 tests), Channel Delivery (§23, 20 tests), Task Engine + Compression (§24–25, 45 tests)

### 📁 Files Changed

| File | Change |
|------|--------|
| **`tasks.py`** | **New** — unified task engine replacing `workflows.py` + `timer_tool.py` |
| **`tools/task_tool.py`** | **New** — 5 sub-tools for task CRUD + execute |
| **`tools/timer_tool.py`** | **Deleted** — subsumed by `task_tool.py` |
| **`agent.py`** | `_model_override_var` ContextVar; `_get_compressor()` rewritten with 3 modes (Smart/Deep/Off); `EmbeddingsFilter` import; multi-interrupt support |
| **`app_nicegui.py`** | Tabbed home screen (Tasks + Activity); Task Edit dialog; Settings tabs 12→11; Retrieval Compression selector; wider layout |
| **`channels/telegram.py`** | New `send_outbound()` with RuntimeError guard |
| **`channels/email.py`** | New `send_outbound()` via Gmail OAuth |
| **`models.py`** | `get_llm_for()` context cap with `min(model_max, user_setting)` |
| **`prompts.py`** | Removed timer instructions; added TASKS & REMINDERS section (~45 lines) |
| **`tools/registry.py`** | Global config: `get_global_config()` / `set_global_config()` |
| **`tools/__init__.py`** | `timer_tool` → `task_tool` import swap |
| **`memory_extraction.py`** | New `get_extraction_status()` |
| **`installer/thoth_setup.iss`** | `workflows.py` → `tasks.py`, `timer_tool.py` → `task_tool.py` |
| **`test_suite.py`** | 4 new sections (§21–25), 86 new tests |

---

## v3.4.0 — Browser Automation

Full browser automation via Playwright, giving the agent the ability to navigate websites, click elements, fill forms, and manage tabs in a visible Chromium window — plus browser snapshot compression for long browsing sessions and a fix for the gold color regression.

### 🌐 Browser Tool

A new `browser_tool.py` module gives the agent 7 browser sub-tools for autonomous web browsing in a real, visible browser window.

- **Shared visible browser** — runs with `headless=False` so the user can see what the agent is doing and intervene (e.g. type passwords, solve CAPTCHAs)
- **Persistent profile** — `launch_persistent_context()` stores cookies, logins, and localStorage in `~/.thoth/browser_profile/` so sites stay logged-in across restarts
- **Accessibility-tree snapshots** — after every action the tool captures the page's accessibility tree, assigning numbered references (`[1]`, `[2]`, …) to interactive elements so the model can click/type by number
- **Smart snapshot filtering** — deduplicates links, drops hidden elements, soft-caps at 100 interactive elements, and truncates at 25K chars to stay within context limits
- **7 sub-tools**:
  - `browser_navigate` — go to a URL
  - `browser_click` — click an interactive element by its reference number
  - `browser_type` — type text into an input element by reference number
  - `browser_scroll` — scroll the page up or down
  - `browser_snapshot` — take a fresh accessibility snapshot of the current page
  - `browser_back` — go back one page in browser history
  - `browser_tab` — manage tabs (list, switch, new, close)
- **Browser channel detection** — automatically detects installed Chrome, then Edge (Windows), then falls back to Playwright's bundled Chromium
- **PID-scoped crash recovery** — detects stale browser processes from previous crashes and cleans up the profile lock before relaunching
- **Background workflow blocking** — browser actions are blocked when running inside a background workflow

### 🧠 Browser Snapshot Compression

Long browsing sessions (6–10+ actions) can produce 150K+ characters of accessibility snapshots, easily overflowing the context window. A new pre-model trimming pass compresses older browser results.

- **Keep last 2 snapshots in full** — the two most recent browser tool results are sent to the LLM unmodified
- **Compact stubs for older results** — older snapshots are replaced with a one-line stub containing the URL, page title, and action name (`[Prior browser navigate — URL: …, Title: …. Full snapshot omitted to save context.]`)
- **Checkpoint preservation** — only the LLM-visible copy is trimmed; full snapshots remain in the conversation checkpoint for the UI

### 🎨 Gold Color Fix

- **Root cause** — NiceGUI 3.8.0's `ui.html()` defaults to `sanitize=True`, which uses the browser's `setHTML()` Sanitizer API; a WebView2 auto-update between March 12–18 enabled the Sanitizer, which strips inline `style` attributes — breaking all gold-colored text
- **Fix** — added `sanitize=False` to all 18 `ui.html()` calls in `app_nicegui.py` to bypass the Sanitizer API

### 🛠️ Other Improvements

- **Sidebar tagline** — changed from *"Your Knowledgeable Personal Agent"* to *"Personal AI Sovereignty"*
- **System prompt updates** — `prompts.py` updated with BROWSER AUTOMATION routing rules, guiding the agent to use `browser_*` tools when the user mentions browsing and `read_url` only for raw text extraction
- **Test suite** — 293 → 322 tests (added browser tool registration, sub-tool count, snapshot filtering, crash recovery, tab management, and channel detection tests)

### Files Changed

| File | Change |
|------|--------|
| **`tools/browser_tool.py`** | **New** — browser automation tool with `BrowserSession`, `_detect_channel()`, 7 sub-tools, accessibility snapshot with smart filtering, PID-scoped crash recovery, persistent profile |
| **`agent.py`** | Browser snapshot compression in `_pre_model_trim()` — keeps last 2 full, stubs older snapshots |
| **`app_nicegui.py`** | `sanitize=False` on all 18 `ui.html()` calls (gold fix); sidebar tagline changed to *"Personal AI Sovereignty"* |
| **`tools/__init__.py`** | Added `browser_tool` import |
| **`prompts.py`** | BROWSER AUTOMATION routing rules in system prompt |
| **`requirements.txt`** | Added `playwright~=1.58` |
| **`test_suite.py`** | Browser tool tests (293 → 322) |

---

## v3.3.0 — Shell Access & Stop Button

Full shell access with safety classification, a reliable stop button with clean generation cancellation, and filesystem sandboxing improvements.

### 🖥️ Shell Tool

A new `shell_tool.py` module gives the agent the ability to run shell commands on the user's machine — making Thoth a true system assistant.

- **Persistent sessions** — each conversation thread gets its own shell session; `cd`, environment variables, and other state persists across commands
- **3-tier safety classification** — every command is classified before execution:
  - **Safe** (auto-executes) — read-only commands like `ls`, `pwd`, `cat`, `git status`, `pip list`, `echo`, `df`
  - **Moderate** (user approval required) — system-modifying commands like `pip install`, `apt`, `brew`, `kill`, `chmod`, `rm`
  - **Blocked** (rejected outright) — dangerous commands like `shutdown`, `reboot`, `mkfs`, `:(){ :|:& };:`
- **Background workflow blocking** — shell commands are automatically blocked when running inside a background workflow to prevent unattended destructive actions
- **Inline terminal panel** — command output appears in a collapsible terminal panel in the chat UI with clear and history controls
- **History persistence** — command history is saved per-thread in `~/.thoth/shell_history.json` and reloaded when you revisit a conversation
- **Session cleanup** — shell sessions and history entries are cleaned up when threads are deleted

### ⏹️ Stop Button Overhaul

The stop button has been rebuilt from scratch for reliable generation cancellation.

- **`threading.Event` cancellation** — replaces the old boolean flag with a proper `threading.Event` for race-free stop signalling
- **Drain mechanism** — after stop is signalled, the consumer drains the streaming queue until the producer's sentinel `None` arrives or a 30-second timeout expires, preventing stale tokens from leaking into the next generation
- **Checkpoint marker** — a `⏹️ *[Stopped]*` marker is appended to the conversation checkpoint so thread reloads show that a generation was interrupted (works for both mid-thinking and mid-tool-call stops)
- **Orphaned tool call repair** — `repair_orphaned_tool_calls()` now unconditionally appends the stop marker, fixing mid-tool-call stops where no orphans exist but the generation was still interrupted
- **UI feedback** — stop button shows an hourglass icon during the drain phase

### 📁 Filesystem Sandboxing

- **`workspace_*` tool renaming** — all filesystem tools are now prefixed with `workspace_` (e.g. `workspace_read_file`, `workspace_list_directory`) so the LLM understands their scope is limited to the configured workspace folder
- **Out-of-workspace rejection** — file operations targeting paths outside the workspace are rejected with a clear error message directing the agent to use `run_command` instead
- **Filesystem vs Shell routing rules** — the system prompt now includes explicit routing guidelines: `workspace_*` tools for files inside the workspace, `run_command` for anything outside

### 🛠️ Other Improvements

- **Settings tab reorder** — the 12 Settings tabs have been reordered for better workflow (Models first, then Memory, Voice, Workflows, System, Tracker, etc.)
- **System tab** — the old "Filesystem" settings tab has been renamed to "System" with a terminal icon, now containing both filesystem workspace configuration and shell settings
- **Terminal panel UI** — inline terminal panel in chat with toggle bar, auto-show on shell output, clear button, and history reload on thread switch
- **Agent prompt updates** — `prompts.py` updated with FILESYSTEM vs SHELL ROUTING rules, destructive tool name updates, and shell usage guidance
- **Test suite** — 270 → 293 tests (added shell tool tests, stop button tests, filesystem sandboxing tests)

### Files Changed

| File | Change |
|------|--------|
| **`tools/shell_tool.py`** | **New** — shell tool with `ShellSession`, `ShellSessionManager`, `classify_command()`, 3-tier safety, persistent sessions, history |
| **`agent.py`** | `threading.Event` stop mechanism, `repair_orphaned_tool_calls()` with unconditional stop marker, `AIMessage` import, `raw_name` in tool_done payload |
| **`app_nicegui.py`** | Stop button drain mechanism, inline terminal panel, System tab rename, settings tab reorder, shell cleanup on thread delete, `code-friendly` markdown extra |
| **`tools/filesystem_tool.py`** | `_is_outside_workspace()` guard, `workspace_*` renaming, out-of-workspace rejection |
| **`tools/__init__.py`** | Added `shell_tool` import |
| **`prompts.py`** | FILESYSTEM vs SHELL ROUTING rules, destructive tool name updates |
| **`test_suite.py`** | Shell tool tests, stop button tests, filesystem sandboxing tests (270 → 293) |

---

## v3.2.0 — Smart Context & Memory Overhaul

Automatic conversation summarization for unlimited conversation length, a complete rewrite of the memory deduplication system, and centralized prompt management.

### 🧠 Memory System Overhaul

The memory deduplication pipeline has been completely rewritten to fix a critical bug where background extraction could create duplicates or update the wrong memory.

#### Deterministic Dedup (replaces semantic dedup)
- **`find_by_subject()` for live saves** — when the agent saves a memory, an exact normalised-subject lookup (SQL) checks if one already exists in the same category; if it does, the richer content is kept silently — no duplicates created
- **Cross-category dedup for extraction** — background extraction now passes `category=None` to `find_by_subject()`, matching against all categories. This prevents fragmentation when the extraction LLM classifies a fact differently than the live tool (e.g. a birthday saved as `person/Dad` won't be re-created as `event/Dad`)
- **Why not semantic?** — semantic similarity (cosine) proved unreliable for dedup: short extracted content ("Priya") vs rich live content ("User's sister is named Priya and she lives in Manchester") scored only 0.78 — well below any safe threshold. Semantic search remains the right tool for *recall*; deterministic SQL is the right tool for *dedup*

#### Source Tracking
- **`source` column** — every memory is tagged `live` (agent during chat) or `extraction` (background scanner) for diagnostics
- **Migration** — existing databases are automatically migrated via `ALTER TABLE`

#### Active Thread Exclusion
- **`set_active_thread()` API** — the UI layer tells the extractor which thread is currently active; background extraction skips it to avoid race conditions with the live agent

#### Extended Update
- **`update_memory()`** — now accepts optional `subject`, `tags`, `category`, and `source` keyword arguments, not just content

#### Consolidation
- **`consolidate_duplicates(threshold)`** — utility to scan and merge near-duplicate memories that may have accumulated over time

#### Auto-Recall with IDs
- **Memory IDs in context** — auto-recalled memories now include their IDs (`[id=abc123]`) so the agent can use `update_memory` or `delete_memory` with the exact ID when the user corrects or retracts previously saved information

#### Prompt Guidance
- **DEDUPLICATION section** — system prompt tells the agent that `save_memory` handles dedup automatically
- **UPDATING MEMORIES section** — system prompt instructs the agent to use `update_memory` with the recalled ID for corrections, not create a new memory

### 📝 Context Summarization

A new automatic summarization system that compresses older conversation turns, enabling effectively unlimited conversation length within any context window.

- **Automatic trigger** — when token usage exceeds 80% of the context window, a background summarization compresses older conversation turns into a running summary
- **Protected turns** — the 5 most recent turns are never summarized, preserving immediate conversational context
- **Hard trim safety net** — a secondary 85% budget drops the oldest non-protected messages if summarization alone isn't enough
- **Transparent** — the summary is injected as a system message; the user experience is seamless

### 📄 Centralized Prompts

- **New `prompts.py` module** — all LLM prompts extracted from inline strings into a single file: `AGENT_SYSTEM_PROMPT`, `EXTRACTION_PROMPT`, `SUMMARIZATION_PROMPT`
- **Easier tuning** — modify agent behavior, extraction rules, or summarization instructions in one place

### 🛠️ Other Improvements

- **URL Reader** — `MAX_CHARS` increased from 12,000 → 30,000 for more complete page reads
- **System prompt polish** — improved URL reader guidance, documents tool instructions, YouTube transcript handling, consolidated honesty directives
- **Test suite** — 233 → 270 tests (added context summarization tests + 40 memory system integrity tests)

### Files Changed

| File | Change |
|------|--------|
| **`prompts.py`** | **New** — centralized LLM prompts |
| **`memory.py`** | `source` column, `find_by_subject()`, `find_duplicate()`, `consolidate_duplicates()`, `_normalize_subject()`, extended `update_memory()` and `save_memory()` |
| **`memory_extraction.py`** | `_dedup_and_save()` rewritten (deterministic dedup), `set_active_thread()` API, active thread exclusion |
| **`tools/memory_tool.py`** | `_save_memory()` rewritten with deterministic dedup via `find_by_subject()` |
| **`agent.py`** | Context summarization (`_maybe_summarize()`, `_pre_model_trim()`), auto-recall with memory IDs, prompts extracted to `prompts.py` |
| **`app_nicegui.py`** | `set_active_thread()` wired into thread management |
| **`tools/url_reader_tool.py`** | `MAX_CHARS` 12K → 30K |
| **`test_suite.py`** | Sections 16 (context summarization) and 17 (memory integrity) added |

---

## v3.1.0 — macOS Support & Kokoro TTS

Cross-platform macOS support and a complete TTS engine migration from Piper to Kokoro.

### 🍎 macOS Support

- **Native macOS installer** — `Start Thoth.command` — double-click in Finder to install and launch; auto-installs Homebrew, Python 3.12, and Ollama if not present
- **Apple Silicon & Intel** — works on M1/M2/M3/M4 and Intel Macs (macOS 12+)
- **Thoth.app bundle** — auto-generated `.app` with option to copy to /Applications for Dock/Launchpad access
- **CI-built macOS zip** — GitHub Actions builds the macOS release on a real macOS runner with correct Unix permissions
- **Cross-platform codebase** — all Python modules updated to work on both Windows and macOS (platform-specific imports, path handling, sound playback)

### 🔊 Kokoro TTS (replaces Piper)

- **New TTS engine** — Kokoro TTS via ONNX Runtime replaces Piper TTS on all platforms
- **Cross-platform** — Kokoro runs natively on Windows, macOS (Apple Silicon & Intel), and Linux — Piper only worked on Windows/Linux
- **10 built-in voices** — 5 American (4 female, 1 male), 3 American male, 1 British female, 1 British male (up from 8 Piper voices)
- **Auto-download** — model files (~169 MB) are downloaded automatically on first TTS use; no bundling required in the installer
- **Same streaming UX** — sentence-by-sentence playback, mic gating, code block skipping — all preserved
- **Smaller installer** — Windows installer reduced from ~90 MB to ~30 MB (Piper engine + voice no longer bundled)

### 🛠️ Infrastructure

- **CI updated** — GitHub Actions `ci.yml` now includes a `build-mac-release` job that builds the macOS zip on `macos-latest` and uploads as an artifact
- **Test suite** — 205 tests passing (added Kokoro TTS tests, all platforms)
- **Windows installer** — Piper download steps removed from `build_installer.ps1` and `thoth_setup.iss`

---

## v3.0.0 — NiceGUI, Messaging Channels & Habit Tracker

Complete frontend rewrite from Streamlit to NiceGUI, new messaging channel adapters for Telegram and Email, and a conversational habit/health tracking system.

### 📋 Habit & Health Tracker

A new conversational tracker for logging and analysing recurring activities — medications, symptoms, exercise, periods, mood, sleep, or anything you want to track over time.

#### Tracking
- **Natural-language logging** — tell the agent *"I took my Lexapro"* or *"Headache level 6"* and it offers to log the entry; no forms or dashboards needed
- **Auto-create trackers** — trackers are created on first mention; supports boolean, numeric, duration, and categorical types
- **Backfill** — log entries with a past timestamp: *"I took my meds at 8am"*
- **3 sub-tools** — `tracker_log` (structured input), `tracker_query` (free-text read-only), `tracker_delete` (destructive, requires confirmation via interrupt)

#### Analysis
- **7 built-in analyses** — adherence rate, current/longest streaks, numeric stats (mean/min/max/σ), frequency (per week/month), day-of-week distribution, cycle estimation (period tracking), co-occurrence between any two trackers
- **Trend queries** — *"Show my headache trends this month"* returns stats + exports CSV for charting
- **Chart chaining** — CSV exports are passed to the existing Chart tool for interactive Plotly visualisations (bar, line, scatter, etc.)
- **Co-occurrence** — *"Do headaches correlate with my period?"* compares two trackers within a configurable time window

#### Privacy & Integration
- **Fully local** — SQLite database at `~/.thoth/tracker/tracker.db`; CSV exports in `~/.thoth/tracker/exports/`
- **Memory separation** — tracker data is excluded from the memory extraction system; logging meds won't pollute your personal knowledge base
- **Agent prompt integration** — system prompt instructs the agent to confirm before logging and to chain to `create_chart` for visual outputs

### 🎯 Context-Size Capping

- **Automatic model-max enforcement** — if you select a context window larger than the model's native maximum (e.g. 64K on a 40K-max model), trimming and the token counter automatically use the model's actual limit instead of the user-selected value
- **Model metadata query** — `get_model_max_context()` queries Ollama's `show()` API for the model's `context_length` and caches the result per model
- **Toast notifications** — a warning toast appears when changing models or context size if the selection exceeds the model's native max, explaining which value will actually be used
- **Settings info label** — the Models tab shows an inline note below the context selector when capping is active

---

### 🖥️ NiceGUI Frontend

The entire UI has been rewritten using [NiceGUI](https://nicegui.io/), replacing Streamlit. The new frontend runs on port **8080** and offers a faster, more responsive experience with true real-time streaming.

- **Full feature parity** — all existing functionality ported: chat interface, sidebar thread manager, settings dialog (now 11 tabs), file attachments, streaming, voice bar, export, workflows
- **Real-time updates** — no more page reloads; token streaming, tool status, and toast notifications update instantly via websocket
- **System tray launcher** — `launcher.py` updated to manage the NiceGUI process
- **Native desktop window** — runs in a native OS window via pywebview instead of a browser tab; `--native` flag passed by default from the launcher
- **Two-tier splash screen** — branded splash (dark background, gold Thoth logo, animated loading indicator) displays while the server starts; tries tkinter GUI first, falls back to a console-based splash if tkinter is unavailable; runs as an isolated subprocess to avoid Tcl/threading conflicts with pystray; self-closes when port 8080 responds
- **First-launch setup wizard** — on first run, a guided dialog lets the user pick a brain model and vision model and download them before the main UI loads
- **Explicit download buttons** — model downloads in Settings are triggered by dedicated Download buttons instead of auto-downloading on selection

### 📬 Messaging Channels

New `channels/` package with two messaging channel adapters:

#### Telegram Bot
- **Long-polling adapter** — connect a Telegram bot via Bot API token
- **Full agent access** — messages are processed by the same ReAct agent with all tools available
- **Thread per chat** — each Telegram chat gets its own conversation thread with a 📱 icon
- **Settings UI** — configure bot token, start/stop, and auto-start on launch from Settings → Channels tab

#### Email Channel
- **Gmail polling** — polls inbox at configurable intervals for new messages
- **OAuth 2.0 authentication** — uses existing Gmail OAuth credentials with re-authenticate button
- **Smart filtering** — responds only to emails from approved senders list
- **Thread per sender** — each email sender gets a dedicated thread with a 📧 icon
- **Auto-start** — channels can be set to auto-start when Thoth launches

### 🔧 Infrastructure

- **Version bump** — v2.2.0 → v3.0.0
- **Installer updated** — Inno Setup script updated for NiceGUI, channels package included; `._pth` patched at install time to add the app directory for channels import; tkinter bundled from system Python for embedded environment
- **Dependencies** — `streamlit` replaced by `nicegui`; `pywebview` added for native window; `pythonnet` added for Python 3.14 compatibility; added missing packages (`apscheduler`, `plyer`, `youtube-search`, `numpy`, `requests`, `pydantic`) to `requirements.txt`
- **Structured logging** — comprehensive `logging` added across 14 modules (`models`, `tts`, `threads`, `api_keys`, `documents`, `agent`, `app_nicegui`, `tools/registry`, `tools/base`, `tools/gmail_tool`, `tools/calendar_tool`, `tools/weather_tool`, `tools/conversation_search_tool`, `tools/system_info_tool`); all output written to `~/.thoth/thoth_app.log` via stderr capture
- **Log noise suppression** — noisy third-party loggers (`httpx`, `httpcore`, `urllib3`, `sentence_transformers`, `transformers`, `huggingface_hub`, `googleapiclient`, `primp`, `ddgs`, `nicegui`, `uvicorn`, etc.) silenced to WARNING+; tqdm/safetensors weight-loading spam suppressed by redirecting stderr during embedding model init; `OPENCV_LOG_LEVEL=ERROR` set at startup
- **Ollama launch fix** — launcher starts `ollama app.exe` (tray icon) instead of bare `ollama serve` for proper Windows integration
- **Unicode fix** — `PYTHONIOENCODING=utf-8` set at startup to prevent cp1252 crashes on non-ASCII model output
- **Lazy FAISS initialization** — embedding model and vector store are now lazy-loaded via getter functions to avoid double-initialization caused by NiceGUI's `multiprocessing.Process` (Windows spawn) re-importing the module
- **Old Streamlit app** — `app.py` kept in repo but git-ignored; not deleted

---

## v2.2.0 — Workflows

A new workflow engine for reusable, multi-step prompt sequences with scheduling support.

---

### ⚡ Workflow Engine

Create named workflows — ordered sequences of prompts that run in a fresh conversation thread. Each step sees the output of the previous one, enabling chained research → summarisation → action pipelines.

#### Core Features
- **Multi-step prompt sequences** — define 1+ prompts that execute sequentially in a single thread
- **Template variables** — `{{date}}`, `{{day}}`, `{{time}}`, `{{month}}`, `{{year}}` are replaced at runtime
- **Live streaming** — workflows stream in real-time with a step progress indicator in the chat header
- **Background completion** — navigate away mid-workflow and it continues silently; the sidebar shows a running indicator
- **Desktop notifications** — scheduled and background runs trigger a Windows notification on completion

#### Scheduling
- **Daily schedule** — run a workflow automatically at a specific time every day
- **Weekly schedule** — run on a specific day and time each week
- **Scheduler engine** — background thread checks for due workflows every 60 seconds
- **Enable/disable** — toggle scheduled workflows on or off without deleting the schedule

#### UI
- **Home screen tiles** — workflows appear as clickable cards on the home screen (no thread selected) with Run buttons
- **Inline quick-create** — create new workflows directly from the home screen
- **Settings → Workflows tab** — full management view with name, icon, description, prompt editor (add/remove/reorder steps), schedule config, run history
- **Duplicate & Delete** — one-click workflow cloning and deletion
- **Run history** — past executions shown per workflow with timestamps, step counts, and status

#### Pre-built Templates
Ships with 4 starter workflows that can be customised or deleted:
- **📰 Daily Briefing** — top news + weather + today's calendar (3 steps)
- **🔬 Research Summary** — search latest AI developments + summarise with citations (2 steps)
- **📧 Email Digest** — check Gmail inbox + summarise by priority (2 steps)
- **📋 Weekly Review** — past week's calendar events + review and recommendations (2 steps)

#### Safety
- **Destructive tool exclusion** — background workflow runs automatically exclude destructive tools (send email, delete files, etc.) so they can never execute unattended; the LLM adapts by using safe alternatives (e.g. creating a draft instead of sending)
- **Scheduler double-fire prevention** — `last_run` is set immediately when a scheduled workflow triggers, before execution begins, preventing duplicate runs within the cooldown window

### 🔔 Unified Notification System

A new `notifications.py` module replaces scattered notification calls with a single `notify()` function that fires across three channels simultaneously:

- **Desktop notifications** — via plyer, with timestamped messages showing when the task actually completed
- **Sound effects** — via winsound (lazy-imported for cross-platform safety), played asynchronously in a background thread
- **In-app toasts** — queued for the next Streamlit rerun via `drain_toasts()`, with emoji icons

#### Sound Files
- `sounds/workflow.wav` — two-tone chime (C5→E5) on workflow completion
- `sounds/timer.wav` — 5-beep alert (A5) for timer expiration

Both generated as clean sine-wave tones via Python's `wave` module.

### 🎨 UI Polish

- **Sidebar running indicator** — simplified from step count (`⏳ 2/4`) to just `⏳` since the sidebar doesn't auto-refresh
- **Settings tab renamed** — "🎛️ Preferences" → "🎤 Voice" to better describe the tab's contents
- **Workflow emoji picker** — replaced free-text icon input with a selectbox of 20 curated emojis
- **Streamlit sidebar toggle** — added `.streamlit/config.toml` with `toolbarMode = "minimal"` and `hideTopBar = true`

### 📦 Dependency & Compatibility

- **`streamlit>=1.45`** pinned in `requirements.txt` for `st.tabs` stability
- **`winsound` lazy import** — non-Windows platforms gracefully skip sound playback instead of crashing

#### Technical Details
- **New modules** — `workflows.py` (workflow engine + scheduler), `notifications.py` (unified notify + toast queue)
- **New assets** — `sounds/workflow.wav`, `sounds/timer.wav`
- **New config** — `.streamlit/config.toml` (sidebar/toolbar settings)
- **Prompt chaining** — first step streams live, subsequent steps continue via `stream_agent` or fall back to `invoke_agent` in background
- **Thread naming** — workflow threads are prefixed with ⚡ and include the workflow name and timestamp
- **Settings tab count** — Settings dialog now has 10 tabs (added Workflows, renamed Preferences → Voice)
- **Background flag** — `threading.local()` (`_tlocal`) flags background workflows; agent graph cache key includes `bg:{True/False}` for separate tool sets
- **Timer tool updated** — replaced inline `_notify()` with `notifications.notify()` for consistent sound + desktop + toast

---

## v2.1.0 — Semantic Memory & Voice Simplification

A major upgrade to the memory system and a complete simplification of the voice pipeline.

---

### 🧠 Semantic Memory System

The memory system has been upgraded from keyword-based search to full **FAISS semantic vector search** with automatic recall and background extraction.

#### Semantic Search
- **FAISS vector index** — memories are now embedded with `Qwen3-Embedding-0.6B` and stored in a FAISS index at `~/.thoth/memory_vectors/`
- **Cosine similarity search** — `semantic_search()` replaces the old keyword `LIKE` queries for much better recall on indirect/paraphrased queries
- **Auto-rebuild** — the FAISS index automatically rebuilds on any memory mutation (save, update, delete)

#### Auto-Recall
- **Automatic memory injection** — before every LLM call, the current user message is embedded and the top-5 most relevant memories (threshold ≥ 0.35) are injected as a system message
- **Assertive phrasing** — recalled memories are presented as "You KNOW the following facts about this user" so the model treats them as ground truth
- **System prompt reinforcement** — the agent is explicitly instructed to save buried personal info alongside other requests

#### Background Memory Extraction
- **LLM-powered extraction** — on startup and every 6 hours, past conversations are scanned by the LLM to extract personal facts (names, preferences, projects, etc.)
- **Semantic deduplication** — extracted facts are compared against existing memories using cosine similarity; duplicates (> 0.85) update existing entries, novel facts create new ones
- **Incremental scanning** — only conversations updated since the last extraction run are processed
- **State persistence** — extraction timestamps tracked in `~/.thoth/memory_extraction_state.json`
- **New module** — `memory_extraction.py` added to the codebase

### 🎤 Voice Pipeline Simplification

The voice pipeline has been completely rewritten for reliability and simplicity.

#### What Changed
- **Removed wake word detection** — no more OpenWakeWord, ONNX models, or "Hey Jarvis"/"Hey Mycroft" activation
- **Removed `wake_models/` directory** — deleted all bundled ONNX wake word model files
- **Removed auto-timeout and heartbeat** — no more inactivity timer or browser heartbeat polling
- **Removed follow-up mode** — no more timed mic re-open window after TTS playback
- **Removed tool call announcements** — TTS no longer speaks tool names aloud during execution

#### New Design
- **Toggle-based activation** — simple manual toggle to start/stop listening
- **4-state machine** — clean state transitions: `stopped` → `listening` → `transcribing` → `muted`
- **CPU-only Whisper** — faster-whisper runs exclusively on CPU with int8 quantization for consistent performance
- **Medium model support** — added `medium` to the Whisper model size options (tiny/base/small/medium)
- **Voice-aware responses** — voice input is tagged with a system hint so the agent responds conversationally
- **Status safety net** — auto-unmutes when TTS finishes but pipeline state is stuck on "muted"

### 🔊 TTS Markdown-to-Speech Improvements

The `_MD_STRIP` regex pipeline in `tts.py` has been overhauled for cleaner speech output:
- Fixed bold/italic/strikethrough pattern ordering (triple before double before single)
- Added black circle, middle dot, and additional bullet character stripping
- Added numbered list prefix stripping (both `1.` and `1)` styles)
- Moved bullet stripping before emphasis patterns to prevent partial matches
- Removed broken `_italic_` pattern

### 🚀 Startup UX Revamp

- **Live progress steps** — replaced generic "Loading models…" spinner with `st.status` widget showing each initialization step (core modules, documents, models, API keys, voice/TTS, vision, memory extraction)
- **No flicker on reruns** — startup UI only shows on first run; thread switches and page reruns skip it entirely via session state gate
- **Clean banner removal** — startup status wrapped in `st.empty()` placeholder for clean removal after load

### 🧹 Cleanup

- **Deleted `wake_models/` directory** — removed all bundled ONNX wake word model files (alexa, hey_jarvis, hey_mycroft, hey_thought)
- **Cleaned installer references** — removed wake_models from `installer/thoth_setup.iss` and `installer/README.md`
- **Removed OpenWakeWord dependency** — no longer referenced in codebase or acknowledgements

### 📦 Data Storage Updates

Two new entries in `~/.thoth/`:
- `memory_vectors/` — FAISS index (`index.faiss`) and ID mapping (`id_map.json`) for semantic memory search
- `memory_extraction_state.json` — tracks last extraction run timestamp per thread

### 🧹 Codebase Changes

- **Added**: `memory_extraction.py` (background extraction + dedup + periodic timer)
- **Updated**: `memory.py` (FAISS vector index, `semantic_search()`, `_rebuild_memory_index()`, shared embedding model)
- **Updated**: `agent.py` (auto-recall injection in `_pre_model_trim`, updated system prompt for memory awareness)
- **Updated**: `voice.py` (complete rewrite — 4-state toggle machine, CPU-only int8 Whisper, no wake word)
- **Updated**: `tts.py` (overhauled `_MD_STRIP` patterns, removed tool call announcements)
- **Updated**: `app.py` (startup UX revamp, memory extraction integration, voice simplification)
- **Updated**: `tools/memory_tool.py` (`search_memory` now uses `semantic_search()`)
- **Updated**: `installer/thoth_setup.iss` (removed wake_models references)
- **Updated**: `installer/README.md` (removed wake_models from bundled files)
- **Deleted**: `wake_models/` directory (4 ONNX files)

---

## v2.0.0 — ReAct Agent Rewrite

**A complete architectural overhaul.** Thoth v2 replaces the original RAG pipeline with a fully autonomous ReAct agent that can reason, use tools, and carry persistent memory across conversations.

---

### 🏗️ Architecture: RAG Pipeline → ReAct Agent

The original Thoth (v1.x) used a custom LangGraph `StateGraph` with three nodes (`needs_context` → `get_context` → `generate_answer`) to decide whether retrieval was needed, fetch context, and generate cited answers. This worked well for Q&A but couldn't take actions, compose emails, manage files, or remember things.

**Thoth v2** replaces this with a LangGraph `create_react_agent()` — a reasoning loop where the LLM autonomously decides which tools to call, interprets results, and continues until it has a complete answer. The agent can chain multiple tools, retry with different queries, and combine information from several sources in a single turn.

Key changes:
- **`rag.py` removed** — the custom RAG state machine is gone
- **`agent.py` added** — new ReAct agent with system prompt, pre-model message trimming, streaming event generator, and interrupt mechanism
- **Smart context management** — pre-model hook trims history to 80% of context window; oversized tool outputs (e.g. multiple PDFs) are proportionally shrunk so multi-file workflows fit; file reads capped at 80K characters
- **Tool system** — new `tools/` package with `BaseTool` ABC, auto-registration registry, and 19 self-registering tool modules
- **42 sub-tools** exposed to the model (up from 4 retrieval sources)

### 🔧 17 Integrated Tools

Every tool is a self-registering module in `tools/` with configurable enable/disable, API key management, and optional sub-tool selection.

#### Search & Knowledge (7 tools)
- **🔍 Web Search** — Tavily-powered live web search with contextual compression
- **🦆 DuckDuckGo** — free web search fallback, no API key required
- **🌐 Wikipedia** — encyclopedic knowledge retrieval with compression
- **📚 Arxiv** — academic paper search with source URL rewriting
- **▶️ YouTube** — video search + full transcript/caption fetching
- **🔗 URL Reader** — fetch and extract clean text from any web page
- **📄 Documents** — semantic search over user-uploaded files via FAISS vector store

#### Productivity (4 tools)
- **📧 Gmail** — search, read, draft, and send emails via Google OAuth; operations tiered into read/compose/send with individual toggles
- **📅 Google Calendar** — view, search, create, update, move, and delete events via Google OAuth; shares credentials with Gmail
- **📁 Filesystem** — sandboxed file operations (read, write, copy, move, delete) within a user-configured workspace folder; reads PDF, CSV, Excel (.xlsx/.xls), JSON/JSONL, and TSV files; structured data files parsed with pandas (schema + stats + preview); large reads capped at 80K chars; operations tiered into safe/write/destructive
- **⏰ Timer** — desktop notification timers with SQLite persistence via APScheduler; supports set, list, and cancel

#### Computation & Analysis (6 tools)
- **🧮 Calculator** — safe math evaluation via simpleeval — arithmetic, trig, logs, factorials, combinatorics, all `math` module functions
- **🔢 Wolfram Alpha** — advanced computation, symbolic math, unit/currency conversion, scientific data, chemistry, physics
- **🌤️ Weather** — current conditions and multi-day forecasts via Open-Meteo (free, no API key); includes geocoding, wind direction, and WMO weather code descriptions
- **👁️ Vision** — camera capture and screen capture with analysis via Ollama vision models; configurable camera and vision model selection
- **🧠 Memory** — persistent personal knowledge base with save, search, list, update, and delete operations across 6 categories
- **🔍 Conversation Search** — natural language search across all past conversations; keyword matching over checkpoint history with thread names and dates
- **🖥️ System Info** — full system snapshot via psutil: OS, CPU, RAM, disk space per drive, local & public IP, battery status, and top 10 processes by CPU usage
- **📊 Chart** — interactive Plotly charts from data files; structured spec tool supporting bar, horizontal_bar, line, scatter, pie, donut, histogram, box, area, and heatmap; reads from workspace files or cached attachments; auto-picks columns when x/y are omitted; dark theme with interactive zoom/hover/pan

### 🧠 Long-Term Memory

A completely new feature. The agent can now remember personal information across conversations:

- **6 categories**: `person`, `preference`, `fact`, `event`, `place`, `project`
- **Agent-driven saving** — the agent recognizes when you share something worth remembering and saves it automatically
- **Cross-conversation recall** — search and retrieve memories from any conversation
- **Full CRUD** — save, search, list, update, and delete memories via natural language
- **SQLite storage** at `~/.thoth/memory.db` with WAL mode
- **Settings UI** — browse, search, filter by category, and bulk-delete from the Memory tab
- **Destructive confirmation** — deleting memories requires explicit user approval

### 👁️ Vision System

New camera and screen capture integration:

- **Webcam analysis** — *"What's in front of me?"*, *"Read this document I'm holding up"*
- **Screen capture** — *"What's on my screen?"*, *"Describe what I'm looking at"*
- **Configurable models** — choose from gemma3, llava, and other Ollama vision models
- **Multi-camera support** — select which camera to use from Settings
- **Inline display** — captured images appear in the chat alongside the analysis

### 🎤 Voice Input

Fully local, hands-free voice interaction:

- **Wake word detection** — 2 built-in wake words (Hey Jarvis, Hey Mycroft) via OpenWakeWord ONNX models
- **Speech-to-text** — faster-whisper with selectable model size (tiny/base/small)
- **Configurable sensitivity** — wake word threshold slider (0.1–0.95)
- **Audio chime** on wake word detection
- **Voice bar UI** — shows listening/transcribing status with real-time feedback
- **Mic gating** — microphone automatically muted during TTS playback to prevent echo and feedback loops
- **Follow-up mode** — after TTS finishes speaking, the mic re-opens briefly so you can ask follow-up questions without re-triggering the wake word

### 🔊 Text-to-Speech

Neural speech synthesis, fully offline:

- **Piper TTS engine** — bundled with installer at the time (engine + default voice); additional voices downloaded from HuggingFace on demand *(replaced by Kokoro TTS in v3.1.0)*
- **8 voices** — US and British English, male and female variants *(expanded to 10 voices with Kokoro in v3.1.0)*
- **Streaming playback** — responses spoken sentence-by-sentence as tokens stream in
- **Smart truncation** — long responses are summarized aloud with full text in the app
- **Code block skipping** — TTS intelligently skips fenced code blocks
- **Mic gating integration** — coordinates with voice input to mute mic during playback and re-enable after

### 💬 Chat Improvements

- **Streaming responses** — tokens appear in real-time with a typing indicator animation
- **Thinking indicators** — "Working…" status when the model is reasoning
- **Tool call status** — expandable status widgets showing which tools are being called and their results
- **Inline YouTube embeds** — YouTube URLs in responses render as playable embedded videos
- **Syntax-highlighted code blocks** — fenced code blocks render with language-aware highlighting and a built-in copy button via `st.code()`
- **File attachments** — drag-and-drop images, PDFs, CSV, Excel, JSON, and text files into the chat input; images analyzed via vision model, PDFs text-extracted, structured data files parsed with pandas (schema + stats + preview), text files injected as context
- **Inline charts** — interactive Plotly charts rendered inline in chat when the Chart tool is used; charts persist across page reloads; dark theme with zoom/hover/pan
- **Image captions** — user-attached images display as "📎 Attached image", vision captures display as "📷 Captured image"
- **Onboarding guide** — first-run welcome message with tool categories, settings guidance, voice tips, and file attachment instructions; 6 clickable example prompts; `?` button in sidebar to re-display; persistence via `~/.thoth/app_config.json`
- **Startup health check** — verifies Ollama connectivity and model availability on launch with user-friendly error messages
- **Conversation export** — export threads as Markdown, plain text, or PDF with formatted role headers and timestamps
- **Stop generation** — circular stop button to cancel streaming at any time- **Live token counter** — gold-themed progress bar in the sidebar showing real-time context window usage based on trimmed (model-visible) history
- **Truncation warnings** — inline warnings when file content was truncated to fit context
- **Error recovery** — agent tool loops (GraphRecursionError) are caught gracefully with a user-friendly message; orphaned tool calls are automatically repaired
### 🛡️ Destructive Action Confirmation

The agent now uses LangGraph's `interrupt()` mechanism to pause and ask for user confirmation before performing dangerous operations:

- File deletion and moves (Filesystem)
- Sending emails (Gmail)
- Moving and deleting calendar events (Calendar)
- Deleting memories (Memory)

The user sees a confirmation dialog with the action details and can approve or deny.

### ⚙️ Settings Overhaul

The Settings dialog has been expanded from a simple panel to a **9-tab dialog**:

1. **🤖 Models** — brain model selection, context window slider, vision model selection, camera picker
2. **🔍 Search** — toggle and configure search tools (Web Search, DuckDuckGo, Wikipedia, Arxiv, YouTube, Wolfram Alpha) with inline API key inputs and setup instructions
3. **📄 Local Documents** — upload, index, and manage documents for the FAISS vector store
4. **📁 Filesystem** — workspace folder picker, operation tier checkboxes (read/write/destructive)
5. **📧 Gmail** — OAuth setup with step-by-step instructions, credentials path picker, authentication status, operation tier checkboxes
6. **📅 Calendar** — OAuth setup (shared credentials with Gmail), authentication, operation tiers
7. **🔧 Utilities** — toggle Timer, URL Reader, Calculator, Weather tools
8. **🧠 Memory** — enable/disable, browse stored memories, search, filter by category, bulk delete
9. **🏛️ Preferences** — voice input (wake word, Whisper model, sensitivity), TTS (voice selection, speed) *(TTS engine changed to Kokoro in v3.1.0)*

### 🖥️ System Tray Launcher

`launcher.py` provides a system tray experience:

- **Tray icon** with color-coded voice state (green = listening, yellow = processing, grey = off)
- **Manages Streamlit subprocess** on port 8501
- **Auto-opens browser** on launch
- **Polls `~/.thoth/status.json`** for live state updates
- **Graceful shutdown** — clean process termination on Quit

### 📦 Data Storage

All user data now lives in `~/.thoth/`:

- `threads.db` — conversation history and LangGraph checkpoints
- `memory.db` — long-term memories (new)
- `api_keys.json` — API keys
- `tools_config.json` — tool enable/disable state and configuration (new)
- `model_settings.json` — selected model and context size (new)
- `processed_files.json` — tracked indexed documents
- `status.json` — voice state for system tray (new)
- `timers.sqlite` — scheduled timer jobs (new)
- `gmail/` — Gmail OAuth tokens (new)
- `calendar/` — Calendar OAuth tokens (new)
- `piper/` — Piper TTS engine and voice models *(replaced by `kokoro/` in v3.1.0)*

### 🧹 Codebase Changes

- **Removed**: `rag.py` (old RAG pipeline — dead code, no longer imported)
- **Added**: `agent.py`, `memory.py`, `voice.py`, `tts.py`, `vision.py`, `launcher.py`
- **Added**: `tools/` package with 16 tool modules, `base.py` (ABC), `registry.py` (auto-registration)
- **Updated**: `app.py` (complete UI rewrite — streaming, voice bar, Settings dialog, export, attachments)
- **Updated**: `threads.py` (added `_delete_thread`, `pick_or_create_thread`)
- **Updated**: `models.py` (added context size management, vision model support)
- **Updated**: `documents.py` (moved vector store to `~/.thoth/`)
- **Default model**: Changed from `qwen3:8b` to `qwen3:14b`

---

## v1.1.0 — Sharpened Recall

### RAG Pipeline Improvements
- Contextual compression retrieval — each retriever wrapped with `ContextualCompressionRetriever` + `LLMChainExtractor`
- Query rewriting — follow-up questions automatically rewritten into standalone search queries
- Parallel retrieval — all enabled sources queried simultaneously via `ThreadPoolExecutor`
- Context deduplication — embedding-based cosine similarity at within-retrieval and cross-turn levels
- Character-based context & message trimming
- Smarter context assessment — embedding similarity check before LLM fallback

### UI Improvements
- Auto-scroll to show new messages and thinking spinner

---

## v1.0.0 — Initial Release

- Multi-turn conversational Q&A with persistent threads
- 4 retrieval sources: Documents (FAISS), Wikipedia, Arxiv, Web Search (Tavily)
- Source citations on every answer
- Document upload and indexing (PDF, DOCX, TXT)
- Dynamic Ollama model switching with auto-download
- In-app API key management
- LangGraph RAG state machine (`needs_context` → `get_context` → `generate_answer`)
