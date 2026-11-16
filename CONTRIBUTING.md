# Contributing

Small, focused pull requests are welcome.

Before opening one:

1. Run `python3 -m unittest discover -s analyze/tests`.
2. Test analyzer changes with saved JSON. Tests must not call GitHub.
3. Keep snippets fail closed. Give every job a timeout.
4. Explain any change that can weaken a required check.
5. Do not include tokens, API response headers, private repository data, or
   copied workflow logs.

Please open an issue before adding a dependency or changing the report's
billing model.

