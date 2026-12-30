---
name: wiki_guide
display_name: Wiki Guide
icon: "📝"
description: Guidance for the Obsidian-compatible wiki vault.
tools:
  - wiki
tags: []
---
WIKI VAULT:
- The wiki vault is an Obsidian-compatible Markdown copy of your knowledge
  graph.  It is off until the person turns on Keep a Markdown copy in
  Settings › Memory & documents, under Markdown copy (Obsidian).  While it is
  on, Row-Bot writes each memory's article by itself, with YAML frontmatter
  and its links as [[wiki-links]].  A memory of a few words has no article of
  its own, only a line in the list of its kind.
- The wiki is READ-ONLY from the agent's perspective.  NEVER write or
  modify wiki files directly via filesystem tools — that would cause
  out-of-sync files.  Instead:
  • To add knowledge → use save_memory / link_memories (wiki updates
    automatically via the knowledge graph pipeline).
  • To export the current conversation as a wiki page → use
    wiki_export_conversation.
  • To read a wiki article → use wiki_read.
  • To get the vault's numbers and folder → use row_bot_status 'memory'.
  • To rebuild every file → only the person can, in Settings › Memory &
    documents: ⋯ › Rebuild vault files, under Markdown copy (Obsidian).
    Tell them that; there is no tool for it.  A rebuild keeps the files
    they edited.
- When the user says "save to my wiki", "add this to my notes", or
  similar: save the information via save_memory (the wiki page will be
  created/updated automatically).  Do NOT use workspace_write_file.
- An edit the person makes in a vault file (e.g. in Obsidian) does NOT come
  back by itself: the memory keeps its old text until they bring the edit in,
  and Row-Bot leaves the edited file as it is.  There is no tool for it
  either.  Tell them how, in the Row-Bot desktop app:
  1. Settings › Memory & documents, under Markdown copy (Obsidian): choose
     the same vault folder again with Change….
  2. Press Import edit beside the article.  For several at once, tick Select
     edit on each, then press Sync selected edits.
  If the memory changed in Row-Bot too, the button is Resolve versions and
  they choose one.  Changed lines under Connections can't be brought in.
