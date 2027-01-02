# Development Guide

This is a guide for developers who would like to contribute to the project.

If you're interested in contributing to mycli, thank you. We'd love your help!
You'll always get credit and appreciation for your work.

## AI Policy

Agent-assisted code is welcome!

We do request:

 * Contributions should reflect improvements which help you in your own
   workflows.  Bugfixes and new features are best addressed with the
   real-world wisdom that only comes from experience.
 * The "Motivation" section of the PR description provided in the PR
   template should be written by a human, not an agent.  It need not
   be long!  Just a single clear sentence, from the heart, is all we
   ask.

Based on the above principles and data, the project will priortize PRs
which address human motivations over PRs deriving from agentic bughunts.
Agentic bughunting is not banned, but let humans come first!

## GitHub Workflow

1. [Fork the repository](https://github.com/dbcli/mycli) on GitHub.

2. Clone your fork locally:

    ```bash
    git clone <url-for-your-fork>
    ```

3. Add the official repository (`upstream`) as a remote repository:

    ```bash
    git remote add upstream git@github.com:dbcli/mycli.git
    ```

4. Once you have added upstream, the following command will pull the latest changes to your local `main`:

    ```bash
    git pull upstream main
    ```

5. Set up [uv](https://docs.astral.sh/uv/getting-started/installation/)
   for development:

    ```bash
    cd mycli
    uv sync --all-extras
    ```

    We've just created a virtual environment and installed all the dependencies
    and tools we need to work on mycli.

6. Create a branch for your bugfix or feature based off the `main` branch:

    ```bash
    git checkout -b <name-of-bugfix-or-feature> main
    ```

7. When your work is ready for the mycli team to review it, push your branch to your fork:

    ```bash
    git push origin <name-of-bugfix-or-feature>
    ```

8. [Create a pull request](https://help.github.com/articles/creating-a-pull-request-from-a-fork/)
   on GitHub.


## Running Mycli with Changes

To run mycli with your local changes:

```bash
uv run mycli
```


## Running the Tests

While you work on mycli, it's important to run the tests to make sure your code
hasn't broken any existing functionality. To run the tests, just run:

```bash
uv run tox
```

### Test Database Credentials

Some tests require a database connection to work. You can tell the tests which
credentials to use by setting the applicable environment variables:

```bash
export PYTEST_HOST=localhost
export PYTEST_USER=mycli
export PYTEST_PASSWORD=myclirocks
export PYTEST_PORT=3306
export PYTEST_CHARSET=utf8mb4
```

Since the default values are

```bash
export PYTEST_HOST=localhost
export PYTEST_USER=root
export PYTEST_PASSWORD=<no password>
export PYTEST_PORT=3306
export PYTEST_CHARSET=utf8mb4
```

for most cases you only need to set the values which differ from the defaults:

```bash
export PYTEST_USER=mycli
export PYTEST_PASSWORD=myclirocks
```

If you would like to run the tests as a user with only the necessary privileges,
create a `mycli` user on your MySQL server and run the following GRANT statements:

```sql
GRANT ALL PRIVILEGES ON `mycli_%`.* TO 'mycli'@'localhost';
GRANT SELECT ON mysql.* TO 'mycli'@'localhost';
GRANT SELECT ON performance_schema.* TO 'mycli'@'localhost';
```

### Editor Tests

Some tests expect the program `ex` to be a symbolic link to `vim`.

In some systems (e.g. Arch Linux) `ex` is a symbolic link to `vi`, which will
change the output and therefore make some tests fail.

You can check this by running:
```bash
readlink -f $(which ex)
```

## Targeted PRs

Focused PRs covering a distinct fix or feature are preferred.  They are easier
to review, easier for tools like `git bisect`, and easier to revert if needed.

If you ever ask yourself "should this idea be moved to a separate PR?", the
answer is always "yes".

# GitHub PR checklist

 * add your name to the `mycli/AUTHORS.txt` file (or make sure it is already there)
 * include a changelog entry file under `doc/changelog.d/`, created by running a command like
    ```bash
    uv run towncrier create +.03_bug_fixes.md --content 'A 100-character description of the change.'
    ```
   where:
    * the `--content` argument is concise, preferably under 100 characters, beginning with a capital letter
     and ending with a period
    * the filename template argument determines the category of the contribution, with the possible values
        * `+.01_breaking_changes`
        * `+.02_features`
        * `+.03_bug_fixes`
        * `+.04_documentation`
        * `+.05_internal`

   The new changelog entry can also be created by hand, but it must be a single file following the same
   conventions as the [towncrier](https://towncrier.readthedocs.io/en/stable/cli.html) command.

   The content of the new changelog entry may use Markdown conventions such as backticks.

   Note that the `--content` argument is subject to the quoting rules of your shell: for instance,
   generally, single-quote characters can't be placed within the outer single-quote delimiters in
   the example.  There are many ways to solve that, depending on your shell, and the ultimate
   workaround is to edit the file created by the command.  towncrier reports the filename for
   you after it is created.

   PRs should no longer modify the toplevel `changelog.md` file, which is generated at release
   time.
 * lint and typecheck by running

    ```bash
    uv run ruff check && uv run ruff format && uv run mypy --install-types .
    ```


### See Also

See also the file `AGENTS.md`, which contains many guidelines for the repo.
It may be useful reading for humans, too!


## Releasing a New Version of Mycli (For Maintainers)

We create a new [release](https://github.com/dbcli/mycli/releases) in GitHub. This triggers a GitHub Action which will

 * run all the tests
 * build a wheel and upload it to PyPI
 * build a Docker image and upload it to ghcr.io

Steps to create a release:

 * Choose a new version number.  Bump the feature version if there are new features pending in `doc/changelog.d/`, otherwise only bump the patch version.
 * Generate a new section at the top of `changelog.md` by running the command
   ```bash
   uv run towncrier build --version <new-version-without-leading-v>
   ```
   which will also clean up pending files in `doc/changelog.d/`, and stage changes with git.  The `towncrier` command requires a numeric version with no leading `v`.
 * PR and merge those changes.
 * Navigate to https://github.com/dbcli/mycli/releases/new .
 * Press "Select Tag" and enter the new version number.  It should be the same as in `changelog.md`, WITH a leading `v`.  It should not already exist as a tag.
 * Press "Generate Release Notes", which will fill in the notes and the title.
 * Sanity check the generated release notes.
 * Press "Publish Release".
