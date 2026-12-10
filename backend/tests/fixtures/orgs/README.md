# Sample organizations (3F)

Fictional organizations for agent tests and evals. Every name, person, phone number and address is
invented, and websites use the reserved `.example` domain, so nothing here describes a real business.

Each folder holds:

- `org.json`: the organization as the CRM would store it (`organization`), plus `expected`, the facts a
  research agent should find in the pages (category, a phrase the claim must contain, and the page it is on),
  and `absent`, things that are *not* stated and must not be claimed as sourced.
- `pages/*.txt`: saved page text, as the web fetch tool (4A) will return it after stripping HTML. The file
  name is the page path (`index.txt` is `/`, `about.txt` is `/about`).

Load them with `tests.helpers.orgs.load_org("sunrise_public_school")` or `all_orgs()`. Add a fixture by adding
a folder; `tests/test_harness.py` checks every folder is complete and that each expected phrase really is on
its page.
