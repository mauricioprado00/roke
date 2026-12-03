# roke — Specification

## 1. Overview

roke is a rofi-based launcher for KeePass databases. It lets the user open a
KeePass database, fuzzy-search or browse its entries, and then either
auto-type a password into the focused window, copy it to the clipboard, or
read the entry's notes.

It is a single Python script, `roke`. Its terminal version, `fuzke` (§4), is
the same script installed under a second name; it uses fzf instead of rofi.

### 1.1 External dependencies

| Purpose          | Tool                                               |
| ---------------- | -------------------------------------------------- |
| Menu / prompt UI | `rofi` (1.7.5 or later); `fzf` for fuzke           |
| Decryption       | `keepassxc-cli`                                    |
| Runtime          | `python3` with `cryptography` (`python3-cryptography`) |
| Auto-type        | `dotool`; `xdotool` is used when `dotool` is missing |
| Clipboard        | `xclip`                                            |
| Remembering      | `libkeyutils.so.1` and `libpam.so.0`, through `ctypes` (§2.3.1) |

### 1.2 Installation

`make install` copies the script to `$(PREFIX)/bin/roke` and links
`$(PREFIX)/bin/fuzke` to it (`PREFIX` defaults to `/usr/local`; `DESTDIR` is
honoured). It also installs `pam/roke` as `/etc/pam.d/roke` (§2.3.1), unless
that file already exists, so local changes survive, or `/etc/pam.d` is not
writable, as in `make install PREFIX=~/.local`. `make uninstall` removes what
it can of these, and `make test` runs the unit tests.

## 2. User flow

```
Database selection ──► (Browse) ──► Unlock ──► Entry list ──► Entry actions
                                                  │               ▲
                                                  └► Navigate groups
```

General behaviour of every menu:

- **Escape** goes back one menu. At the database list it exits.
- Typing filters the list, case-insensitively, using fuzzy matching.

### 2.1 Database selection

The first menu lists recently opened databases that still exist, most recent
first. The final item is always **Choose…**, which opens the directory
browser (§2.2).

**From the command line:** `roke <file.kdbx>` (likewise `fuzke <file.kdbx>`)
skips this menu and goes straight to unlocking (§2.3). The database is added
to the recent databases immediately, before it is unlocked. A path that is not
an existing file is reported as an error and roke exits. Going back from the
password prompt or the entry list leads to this menu.

### 2.2 Directory browser

**Choose…** first shows a list of starting places, in this order:

1. the user's home directory;
2. the XDG user directories Desktop, Documents, Downloads, Music, Pictures and
   Videos, as configured in `~/.config/user-dirs.dirs`;
3. `/`;
4. every directory a database was previously chosen from in this browser.

Only directories that exist are listed, and each appears once.

Selecting a directory lists its contents:

1. KeePass database files (`*.kdbx`, any case);
2. `../`, which moves to the parent directory (absent at `/`);
3. its subdirectories, shown with a trailing `/`.

Each group is sorted by name, and hidden files and directories are not shown.
Selecting a subdirectory lists that subdirectory. Escape returns to the
starting places. Selecting a database records its directory (§2.2, item 4)
and proceeds to unlocking (§2.3).

### 2.3 Unlocking

The user is prompted for the database's master password in a masked rofi
prompt. The database is then decrypted into memory with
`keepassxc-cli export` (§3.1). Key files and hardware keys are not supported.

- **On success:** the database is recorded as recently used (§2.1) and the
  entry list is shown (§2.4).
- **On failure:** the error from `keepassxc-cli` is shown with two options:
  **Try again**, which re-prompts for the password, and **Abort**, which
  exits. Escape also exits.
- **Escape at the password prompt:** returns to the database list.

#### 2.3.1 Remembering the password

After the master password works, roke offers to remember it: a second masked
prompt asks for the user's **login password**, with Escape to skip. Once
remembered, opening the same database asks only for the login password until
the remembered copy expires, two hours after the master password was typed.
Using it does not extend that time.

**Remembering:**

1. PAM checks that the login password is the user's (service `roke`,
   `pam_authenticate` and then `pam_acct_mgmt`, with empty passwords refused).
   Without `/etc/pam.d/roke`, PAM uses its `other` service. After three
   passwords that are not the login password, roke skips remembering.
2. The master password is encrypted with AES-256-GCM. The key is
   `scrypt(login password, random salt, N=2^17, r=8, p=1)`. The associated
   data binds the copy to the database and to its expiry time.
3. The result is stored in the kernel's per-user keyring (`@u`) as a `user`
   key named `roke:` plus the first 32 hex digits of the SHA-256 of the
   database's absolute path. The key's kernel timeout is set to the same
   lifetime, so the kernel deletes it even if roke never runs again.

**Reopening:** when a remembered copy exists, the login password prompt
replaces the master password prompt. Its message shows how much time the copy
has left. The login password decrypts the copy, and the master password it
yields opens the database. PAM is not asked again: a wrong password simply
fails to decrypt.

The remembered copy is deleted, and roke asks for the master password as in
§2.3, when:

- the user presses Escape at the login password prompt;
- three login passwords in a row fail to decrypt it;
- the master password it holds no longer opens the database.

**Options and settings:**

- `roke --skip-saved` neither uses nor offers to remember a password for this
  run. A remembered copy is left as it is.
- `roke --forget` deletes every remembered password; `roke --forget DATABASE`
  deletes only that database's.
- `roke --remember-minutes N` saves the lifetime as `remember-minutes=N` in
  `config` (§3.2), where `0` turns remembering off. The default is 120.

Remembering is off when `libkeyutils` is missing. If the kernel refuses the
key, the error is shown and the database stays open.

### 2.4 Entry list

The entry list contains every entry in the database except:

- entries in the recycle bin;
- earlier versions of entries (entry history);
- entries in excluded groups and their subgroups (§2.6).

**Order:**

1. entries that have been used, most recently used first;
2. **Navigate groups**, which opens the group navigator (§2.6);
3. entries that have never been used, sorted by name.

An entry counts as used whenever any of its actions (§2.5) is performed.

**Row format:** the title followed by its group path, e.g.
`Title  ·  Group > Subgroup`. The root group is omitted, so entries directly
in the root show only their title.

**Filtering:** typed input fuzzy-matches against the entry's title, group
path, URL and username.

**Ranking while filtering:** entries whose title matches come first. rofi's
fuzzy sort scores only the displayed text and favours matches near its start,
which is why the title leads the row. Matches in the group path rank below
title matches, and matches only in the URL or username rank last. A weak fuzzy
title match can still rank below a strong group match. Entries with the same
score keep the order above, and with nothing typed the order is unchanged.

### 2.5 Entry actions

Selecting an entry opens an action menu headed by the entry's full path
(`Group > Subgroup > Title`). The options, in order:

1. **Autotype**
2. **Copy password**
3. **View notes**

Each action records the entry's last use (§3.2). After Autotype or Copy
password roke exits; after View notes it returns to the action menu, unless
a line of the notes was typed or copied (§2.5.3), in which case roke exits.

#### 2.5.1 Autotype

After a 500 ms start delay, which lets focus return to the target window, the
password is typed with a 25 ms delay between characters. These are KeePassXC's
default Auto-Type delays. fuzke asks for the start delay instead (§4.3).

`dotool` is used when installed, otherwise `xdotool`. The typing program is
started before the delay, so that dotool's virtual keyboard is ready, and the
password is sent to it over stdin.

#### 2.5.2 Copy password

The password is copied to the clipboard (the X `CLIPBOARD` selection) with
`xclip`. The clipboard is not cleared afterwards.

#### 2.5.3 View notes

The notes are shown as a rofi list, one row per line, or `(no notes)` when
empty. They are passed to rofi over stdin, so they are never written to disk
(§3.1).

Selecting a non-blank line opens a menu headed by that line, offering
**Autotype** and **Copy line**. They work like Autotype (§2.5.1) and Copy
password (§2.5.2), but on the line's text. Escape returns to the notes;
selecting a blank line or `(no notes)` does nothing.

### 2.6 Group navigation and exclusion

**Navigate groups** opens the root group. A group's menu lists, in order:

1. `..`, which goes up one level (from the root, back to the entry list);
2. **Exclude group** or **Include group** (§2.6.1), except at the root;
3. its subgroups, shown as `Name >`;
4. the entries directly in that group, shown by title.

Subgroups and entries appear in database order. The menu's message line shows
the group's path, followed by `(excluded from the entry list)` when the group
or one of its ancestors is excluded. Escape behaves like `..`. Selecting an
entry opens its action menu (§2.5), and Escape there returns to the group.

#### 2.6.1 Excluding groups

**Exclude group** hides the group's entries, and those of all its subgroups,
from the entry list (§2.4). They remain reachable through Navigate groups.
For an excluded group the option reads **Include group**, which removes the
exclusion.

A subgroup of an excluded group is hidden through its parent but is not
itself excluded, so its menu offers **Exclude group**. Exclusions apply per
database and survive master password changes (§3.2).

## 3. Security and persistence

### 3.1 Handling secrets

- The database is decrypted only into memory, by reading the XML that
  `keepassxc-cli export` writes to stdout.
- The master password, entry passwords and notes are passed between programs
  only over stdin and stdout pipes. They never appear on a command line, where
  other processes could read them, and are never written to disk.
- **Notes:** no temporary file is created to display them.
- **Remembered passwords** (§2.3.1) are kept only in the kernel keyring, in
  kernel memory that is never swapped, and are encrypted with a key made from
  the login password. They are gone after their timeout and at reboot. If the
  machine hibernates, the hibernation image does contain them. The keyring is
  read and written through `libkeyutils`, and PAM gets the login password
  through its conversation function, so neither password appears on a
  command line.
- Every file roke creates is private to the user (umask `077`: files `0600`,
  directories `0700`), and is written atomically.

### 3.2 Persisted state

All state lives in `~/.config/roke/` (`$XDG_CONFIG_HOME/roke/`):

| File                   | Contents                                    | Protection |
| ---------------------- | ------------------------------------------- | ---------- |
| `recent-databases`     | database paths, newest first, at most 30     | plain text |
| `recent-directories`   | directories, newest first, at most 30        | plain text |
| `excluded-groups`      | one hash per excluded group                  | salted hash |
| `salt`                 | 32 random bytes, hex                         | plain text |
| `config`               | `key=value` settings: `default`, `remember-minutes` | plain text |
| `cache/<id>`           | entry last-use times for one database        | encrypted  |

**Excluded groups:** each line is
`HMAC-SHA256(salt, JSON [absolute database path, group name, …])` in hex. Group
names are never stored, and the file does not depend on the master password,
so it survives password changes. A group is identified by its path, so
renaming or moving the group or the database file drops its exclusion. The
salt is stored next to the hashes, so the hashes defeat precomputed tables
but not someone with access to both files who guesses a group's name.

**Entry last-use times:** `<id>` is the SHA-256 of the database's absolute
path. The file holds a JSON object with a random salt, a nonce and the
ciphertext of a map from entry UUID to Unix time. The key is
`scrypt(master password, salt, N=2^15, r=8, p=1)` and the cipher is
AES-256-GCM. Stored in the clear, this data would reveal which accounts exist
and are in use, and would amount to a usage log.

**Master password change:** if the database unlocks but its last-use file
cannot be decrypted with that password, the master password has changed. The
file is discarded and a new one is started.

## 4. Terminal version (fuzke)

### 4.1 Starting it

The terminal version runs when roke is started:

- as `fuzke`;
- as `roke --cli`;
- as plain `roke` from a terminal, after `roke --default cli`.

`roke --default cli` saves `default=cli` in `~/.config/roke/config` (§3.2), and
`roke --default rofi` switches back. With `default=cli`, roke uses the terminal
version only when its standard input is a terminal; started from a
window-manager key binding or launcher, it still uses rofi. `roke --rofi`
forces rofi for one run.

### 4.2 Differences from the rofi version

The flow, menus, ordering and storage are the same as §2 and §3, except:

- **Menus** are full-screen fzf finders, coloured with ANSI codes (database
  files green, directories and groups blue, titles bold, group paths cyan,
  special rows such as Choose… and Navigate groups magenta). Setting
  `NO_COLOR` turns colours off. fzf uses the terminal's alternate screen, so
  menus, including notes, do not stay in the scrollback.
- **Hidden search text:** fzf 0.44 cannot search text it does not show, so the
  entry list shows the username and URL dimmed after each row.
- **Ranking while filtering:** fzf's own scoring is used. Among equally scored
  matches, those nearer the start of the row win, and then the list order
  (§2.4). As in rofi, a title match usually, but not always, beats a group
  match.
- **Master password** is read from the terminal without echo. Ctrl-C or
  Ctrl-D at the prompt goes back to the database list.
- **Messages:** after copying or typing a password or a line of the notes, a confirmation is printed.
  Errors are printed in red instead of shown in rofi.
- **Untrusted text:** control characters are removed from entry text before
  it is displayed, so an entry cannot inject terminal escape sequences.

### 4.3 Autotype delay

Choosing **Autotype** first opens a menu asking how long to wait before
typing: 1, 2, 3, 5, 10, 15 or 30 seconds. Escape returns to the action menu.

During the wait, a countdown is shown on the terminal while the user switches
to the target window. Ctrl-C cancels the autotype and returns to the action
menu, and nothing is typed. Typing then proceeds as in §2.5.1, with the same
25 ms delay between characters.
