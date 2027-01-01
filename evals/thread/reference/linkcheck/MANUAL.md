# Manual

- `rename <folder> <old> <new>` renames a file and corrects the links to it. Without `--write`, it only says so.
- `duplicates <folder>` lists the links that appear more than once, with every place.
- `replace <folder> <old> <new>` puts a link in the place of another one. Without `--write`, it only says so.
- `insecure <folder>` lists the links that start with `http://`.
- `summary <folder>` prints five figures about the folder.

Every command takes `--skip <folder>` to leave a folder out.
