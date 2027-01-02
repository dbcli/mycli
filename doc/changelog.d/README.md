# doc/changelog.d

## Description

This directory holds changelog entries for changes which are still pending
release.

The entry describing each change is held in a separate file, with the category
of the entry encoded into the filename, example: `+297269ad.04_documentation.md`.

The contents are managed by [towncrier](https://towncrier.readthedocs.io/en/stable/index.html) as
described in `CONTRIBUTING.md`.  A `towncrier create` command is used to create each
file (once per Pull Request), and a `towncrier build` command is used to generate a new
section of the toplevel `changelog.md` from this directory (once per mycli release).

The `towncrier build` command also cleans up the contents of this directory.

It is safe to edit the pending-entry Markdown files directly when needed.

## Purpose

Using towncrier adds a little bit of complexity to creating a pull request,
but that is more than paid back in convenience by the reduction in merge
conflicts.

Without this setup, _most_ PR merges introduce a merge conflict in the shared
static `changelog.md`, requiring contributors to rebase every other pending
PR.

With a single file per entry, merge conflicts due to the changelog do not
occur.

## Persistent files

 * `README.md` -- this document
 * `asterisk_bullets_template.md` -- the Jinja template used when generating content
   for `changelog.md` on release.  This file was forked from https://github.com/twisted/towncrier/blob/trunk/src/towncrier/templates/default.md
   and customized.
