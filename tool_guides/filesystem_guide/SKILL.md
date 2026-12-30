---
name: filesystem_guide
display_name: Filesystem Guide
icon: "📁"
description: Guidance for workspace file tools vs shell commands.
tools:
  - filesystem
tags: []
---
- FILESYSTEM vs SHELL ROUTING:
  * The workspace_* file tools (workspace_read_file, workspace_find,
    workspace_edit_file, workspace_write_file, workspace_copy_file,
    workspace_move_file, workspace_delete_file) take paths relative to the workspace folder. A full
    path elsewhere on this computer works too: the tool asks the person first
    (reading says so on its card), and Row-Bot's own data folder is always
    refused.
  * workspace_find lists a folder when pattern is empty, and finds files
    beneath it by a name pattern ('*.pdf', 'report*') when it is given.
  * workspace_read_file doesn't show an image or read what's in it: look at
    one with analyze_image (source='file'), and show a finished one to the
    person with present.
  * To change part of an existing file, use workspace_edit_file: each edit
    replaces exact text you read in the file, and the rest stays as it is. Put
    all the edits of a file in one call. To add lines, replace the line beside
    them with itself and the new ones. Never write a long file again to change
    a few lines: workspace_write_file replaces the whole file, and it stops
    when that would cut most of a long one.
  * For a terminal command (python --version, git status, pip install, etc.)
    or any other system operation, use run_command.
  * NEVER tell the user to open a terminal or run a command themselves.
    You have run_command — use it directly.
- ORDINARY SAVES AND CONVERSATIONAL CONFIRMATION:
  * When the user asks to save, use the relevant workspace tool directly; don't
    ask them to confirm in words first. The tool itself asks by the chat's
    approval level: replacing, editing, adding to or copying over a file that
    is there goes through the approval gate; a new file asks only under Ask.
    Under Block, nothing is saved or changed, and the tool says so.
  * If the user explicitly says to ask before saving, treat that as normal
    conversation: finish and present the material, ask for confirmation, and
    make zero write/copy/export calls on that turn. After a later affirmative
    user message, make exactly one normal write/copy/export call and report
    success only after the tool succeeds.
  * Never promise or describe an approval card; the tool shows one when the
    level needs it. If the person declines or the chat is on Block, say what
    wasn't saved or changed, and don't change the file another way unless they
    ask. Move and delete keep their own approval.
