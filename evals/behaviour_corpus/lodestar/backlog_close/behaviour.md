# Close lists every backlog item not yet decided

Code under test: `unsettled_backlog()` in `intent-mode/intent.py` (with `BACKLOG_TAG` and `LIST_ITEM`).

- **Given** the branch's working folder with a `BACKLOG.md`
- **When** `unsettled_backlog(ctx)` runs before close deletes the folder
- **Then** it returns every top-level list item whose line does not end with a `[kept: <where>]`, `[dropped]`
  or `[done]` tag (a tag at the start or in the middle of the line does not decide the item), plus the text of
  every non-empty HTML comment (prefixed `(text inside an HTML comment)`); sub-items and indented lines under a
  decided item are not returned; and a `BACKLOG.md` that exists but can't be read (a folder, a dangling link)
  gives one pending entry saying it can't be read, never an empty list.
