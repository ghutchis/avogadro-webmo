# avogadro-webmo

Browse and import [WebMO](https://www.webmo.net/) jobs from Avogadro over its
REST/JSON interface.

Requires Avogadro 2.1 or later.

## Commands

* **Extensions › WebMO › Server Settings…** — point at a server, sign in, and
  keep the session token. The URL may be the login page, the `cgi-bin/webmo`
  directory, a bare host, or the `rest.cgi` endpoint itself. A plain static
  form: Avogadro remembers what was typed and restores it next time, and
  deliberately never remembers a password field, so the server and user name
  come back but the password does not. Signing in also lists your recent jobs,
  so that Open Job starts with them cached. Signing in over plain `http` to
  another machine draws a warning.
* **Extensions › WebMO › Open Job…** — a sortable table of recent jobs; pick
  one and it is loaded as a molecule. Or type a job number, which wins over the
  row picked and need not be in the list.

## What gets imported

`/jobs/{n}/results` returns `schema_name: "QC_JSON"`, which Avogadro parses
natively — `quantumio/qcschema.cpp` treats it as the WebMO variant (Ångströms,
one-based connectivity). So the plugin hands the document straight over rather
than converting it, and geometry, bonding, partial charges, dipole moment,
optimization trajectories and vibrational modes all come across.

The one thing the plugin adds is a name tying the molecule back to its job
number. WebMO names the energy after the method (`uhf_energy`, `pm6_energy`,
`rb3lyp_energy`), which `qcschema.cpp` resolves itself.

Not imported: orbital energies and molecular orbitals. The reader does not read
them, and the REST interface does not expose basis sets or MO coefficients, so
no orbital or cube rendering from a WebMO import.

## Credentials

The server URL, user name and list preferences go to
`<config dir>/avogadro/webmo.json`. The password and session token go to the
system keychain via `keyring`. Where no keychain is available the token — never
the password — falls back to a mode-0600 file next to the config, and the
plugin says so.

A session the server drops early is renewed with the stored password.

## Trying it without Avogadro

```sh
pixi run demo-login                 # defaults to the public demo server, guest/guest
pixi run demo-options               # the exact JSON Avogadro builds the table from
pixi run demo-open 1963204          # import one job
pixi run -e test test               # unit tests, no network
```

## Notes on the REST interface

`/jobs` returns **job numbers only**, capped at 250, so each row of the table
costs one more request at roughly 0.4 s. The server serializes them — a thread
pool measured no faster than doing them one at a time — so the list is capped
("Jobs to list", 25 by default). The whole listing, signing in again included,
gets 20 s, comfortably inside the 30 s Avogadro allows a `--user-options` call.
A list cut short continues where it stopped when reopened. Server Settings has
no such limit.

A finished job never changes again, so its metadata is memoized under
`<cache dir>/avogadro/webmo/`, one file per server and user. Jobs that are
still running or queued are never cached, and the file is trimmed to the 2000
highest job numbers. Each job is saved as it arrives. Measured against the demo
server, listing 25 jobs:

| | time |
|---|---|
| cold | 9.9 s |
| 25 cached, 35 new (60 listed) | 13.6 s |
| fully warm | 0.6 s |

That matters because Avogadro asks a `user-options = "dynamic"` command to
rebuild its options *every* time the menu item is opened. Cached jobs cost
nothing against the 20 s, so a warm list is not cut short.
