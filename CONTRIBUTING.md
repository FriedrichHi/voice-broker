# Contributing

Thank you for looking at this. It is a small project, so a short issue before a bigger change saves both of us time.

**Security problems** don't belong in an issue. See [SECURITY.md](SECURITY.md).

**Before a pull request**

```sh
python -m voice_broker.demo
python -m pip install '.[test]'
python -m pytest -q
```

- Fix a bug with a test that fails without the fix.
- Use invented hosts, names and texts. No real approval link, token, transcript or policy file, not even an old one.
- Say what you tried by hand and on which system, and what you didn't try.

**A new action or connector** needs to answer five questions: what exactly runs, what the person sees on the phone, what happens when they deny it, how you check the result, and what happens if the target changes between the request and the approval. Use a fixed argument list with checked parameters. Example policies stay harmless: no write access, no free-form commands.

**Not wanted, on purpose:** a tool that lets the assistant approve or shorten an approval, retries of a command with an unknown result, and a general shell action in the examples.

Your contribution comes under the project's license, GPL-3.0-or-later.
