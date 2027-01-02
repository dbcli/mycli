## Motivation
<!--- Briefly describe the human, non-agent need driving your contribution. How will this make your life better? -->


## Description
<!--- Describe your changes in detail. -->



## Checklist
<!--- We appreciate your help and want to give you credit. Place an `x` in the boxes below as you complete them. -->
- [ ] I included a Motivation above, written by hand.
- [ ] I added a changelog entry file under `doc/changelog.d/` by running a command like
    ```bash
    uv run towncrier create +.03_bug_fixes.md --content 'A 100-character description of the change.'
    ```
- [ ] I added my name to the `mycli/AUTHORS.txt` file (or it's already there).
- [ ] To lint and format the code, I ran
    ```bash
    uv run ruff check && uv run ruff format && uv run mypy --install-types .
    ```
