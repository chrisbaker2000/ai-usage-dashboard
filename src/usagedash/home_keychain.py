"""A keychain of its own for a standing home whose CLI keeps its login in the macOS keychain under a fixed name.

Antigravity stores its login as one generic-password item (service ``gemini``, account ``antigravity``) through
``/usr/bin/security``, and ``security`` finds the user's keychains through ``$HOME``. A second login made
with the user's own ``HOME`` would replace the item the user's working login is stored in. So each such
standing home is given its own keychain, set as the default and the only user keychain for that ``HOME``,
and every process for that home runs with ``HOME`` set to it.

The keychain has an empty password and never locks by itself. The secret it holds is protected the way
every other standing home's credential file is: by the home being owner-only. A password would have to be
kept somewhere a background agent can read without asking, which protects nothing more. macOS still locks
it on restart, so it is unlocked before every read (``unlock_home_keychain``) and before it is configured
again for a new sign-in (``prepare_home_keychain``).

The keychain is never named ``login.keychain-db``: macOS ties a keychain of that name to the account's login
password and refuses to unlock it with any other (verified on macOS 27.2, 2026-10-29). Every ``security``
call names the keychain by absolute path, so ``security`` acts on exactly the path that was checked: a bare
name would be resolved by ``security`` itself, under ``$HOME/Library/Keychains``, after that check. The call
is made only after the path has been checked to hold a regular file or nothing: ``security`` follows a
link, and would change the settings of whatever keychain it leads to.
"""

import os
import plistlib
import stat
import subprocess
from pathlib import Path
from xml.parsers.expat import ExpatError

from usagedash.credentials import KEYCHAIN_ITEM_NOT_FOUND_EXIT, KEYCHAIN_TIMEOUT_SECONDS, SECURITY_BINARY
from usagedash.errors import ConfigError, CredentialUnavailableError
from usagedash.private import (
    PRIVATE_FILE_MODE,
    ensure_no_ancestor_lets_another_account_replace,
    ensure_private_directory,
    restrict_to_owner,
    what_lets_another_account_access,
    what_lets_another_account_change,
)

KEYCHAIN_FILE_NAME = "usagedash.keychain-db"
KEYCHAIN_PREFERENCES_FILE_NAME = "com.apple.security.plist"
"""Where ``security`` records a ``HOME``'s default keychain and keychain search list (macOS 27.2)."""
KEYCHAIN_PASSWORD = ""
"""Deliberately empty; see the module docstring."""
_PATH_FOR_SECURITY = "/usr/bin:/bin:/usr/sbin:/sbin"


def keychain_path(home: Path) -> Path:
    """Return the keychain file a standing home's CLI uses, whether or not it exists yet."""
    return home / "Library" / "Keychains" / KEYCHAIN_FILE_NAME


def _security_environment(home: Path) -> dict[str, str]:
    """The environment ``security`` runs in for this home: its ``HOME``, a fixed system PATH, nothing else.

    ``security`` reads the keychain search list and the default keychain from ``$HOME/Library/Preferences``.
    Nothing inherited is needed, and an inherited variable could only point it somewhere else.
    """
    return {"HOME": str(home), "PATH": _PATH_FOR_SECURITY}


def _security(home: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    """Run ``/usr/bin/security`` for ``home``, capturing its output so none of it reaches the terminal.

    Raises:
        OSError, subprocess.TimeoutExpired: if it cannot be run or does not finish. Callers translate these.
    """
    return subprocess.run(
        [SECURITY_BINARY, *arguments],
        env=_security_environment(home),
        cwd=home,
        capture_output=True,
        timeout=KEYCHAIN_TIMEOUT_SECONDS,
        check=False,
    )


def _keychain_is_present(keychain: Path) -> bool:
    """Report whether the keychain file is there, refusing anything at its path that is not this home's alone.

    The one check every use of the keychain makes first: preparing it for a sign-in, unlocking it for a
    read, and looking up an item. A hard link is refused as a symbolic link is: the same file under
    another name, such as another standing home's keychain, would make two homes share one login item.

    Raises:
        ConfigError: if the path cannot be examined, holds a link or anything else that is not a file, or
            holds a file with another hard link.
    """
    try:
        status = os.lstat(keychain)
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as error:
        raise ConfigError(f"cannot examine {keychain}: {type(error).__name__}") from error
    if not stat.S_ISREG(status.st_mode):
        raise ConfigError(f"cannot use {keychain}: it is not a regular file; remove it and sign in again")
    if status.st_nlink != 1:
        raise ConfigError(f"cannot use {keychain}: it has another hard link; remove it and sign in again")
    return True


def prepare_home_keychain(home: Path) -> None:
    """Give ``home`` its own keychain, made the default and only user keychain for that ``HOME``.

    Safe to run again: a keychain already there is unlocked and kept, with the login it holds, and the
    settings are applied again. ``home`` must already be a private directory (``standing.prepare_home``).

    Raises:
        ConfigError: if a directory cannot be made private, something other than a keychain file, or one
            with another hard link, is at the keychain's path, an existing keychain will not unlock, or
            ``security`` cannot create or configure the keychain. The message names the step, never
            ``security``'s own output.
    """
    keychain = keychain_path(home)
    for directory in (home / "Library", keychain.parent, home / "Library" / "Preferences"):
        ensure_private_directory(directory)
    if _keychain_is_present(keychain):
        # Why first: an existing keychain may carry an access entry or mode from before; it is made
        # owner-only before it is unlocked, not only after.
        _restrict_keychain_file(keychain)
        _configure(
            home,
            "unlock the keychain",
            "unlock-keychain",
            "-p",
            KEYCHAIN_PASSWORD,
            str(keychain),
            remedy=f"; remove {keychain} and sign in again",
        )
    else:
        _configure(home, "create the keychain", "create-keychain", "-p", KEYCHAIN_PASSWORD, str(keychain))
    _configure(home, "make the keychain the default", "default-keychain", "-d", "user", "-s", str(keychain))
    _configure(home, "list the keychain", "list-keychains", "-d", "user", "-s", str(keychain))
    _configure(home, "stop the keychain locking itself", "set-keychain-settings", str(keychain))
    _restrict_keychain_file(keychain)


def _configure(home: Path, step: str, *arguments: str, remedy: str = "") -> None:
    """Run one ``security`` step for ``home``; ``remedy`` is appended to the message if it exits nonzero.

    Raises:
        ConfigError: if ``security`` cannot run, or exits nonzero.
    """
    try:
        completed = _security(home, *arguments)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ConfigError(f"cannot {step} for {home}: {type(error).__name__}") from None
    if completed.returncode != 0:
        raise ConfigError(f"cannot {step} for {home}: security exited {completed.returncode}{remedy}")


def _restrict_keychain_file(keychain: Path) -> None:
    """Make the keychain file owner-only, access-control list included; ``security`` creates it world-readable.

    Raises:
        ConfigError: if it is a link or cannot be changed.
    """
    try:
        descriptor = os.open(keychain, os.O_RDONLY | os.O_NOFOLLOW)
    except (OSError, ValueError) as error:
        raise ConfigError(f"cannot use {keychain}: {type(error).__name__}") from error
    try:
        restrict_to_owner(descriptor, PRIVATE_FILE_MODE)
    except OSError as error:
        raise ConfigError(f"cannot use {keychain}: {type(error).__name__}") from error
    finally:
        os.close(descriptor)


def holds_item(home: Path, service: str, account: str) -> bool | None:
    """Report whether ``home``'s keychain holds a generic-password item, without reading its secret.

    Returns None when that cannot be told: no keychain file, something else at its path, or a lookup
    that failed for another reason than the item being absent. A caller must not treat None as absence.
    """
    keychain = keychain_path(home)
    try:
        if not _keychain_is_present(keychain):
            return None
        completed = _security(home, "find-generic-password", "-s", service, "-a", account, str(keychain))
    except (ConfigError, OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode == 0:
        return True
    return False if completed.returncode == KEYCHAIN_ITEM_NOT_FOUND_EXIT else None


def keychain_preferences_path(home: Path) -> Path:
    """Return the file ``security`` keeps ``home``'s default keychain and search list in."""
    return home / "Library" / "Preferences" / KEYCHAIN_PREFERENCES_FILE_NAME


def _refuse_a_keychain_another_account_can_reach(home: Path, keychain: Path) -> None:
    """Refuse unless the keychain, and what decides which keychain ``security`` uses, are this account's alone.

    Run once the way to the keychain has passed
    (``_refuse_a_way_to_the_keychain_another_account_can_change``) and the keychain is there. In order:
    ``Library/Preferences`` and the keychain must each be there and private; and the keychain
    preferences file must be there, a regular file only this account can change, that names
    this home's keychain and no other as default and search list (``_preferences_select_only``). Without
    the file a new ``security`` process searches no keychain. macOS writes it readable by all, which is
    accepted because it names keychains, not secrets; but a link, something other than a file, a file
    another account could rewrite, or one naming another keychain would send ``security`` to another
    keychain, such as the working login's.

    Each refusal says what will recover it. Signing in again re-creates a missing level, makes one others
    can only read private, and rewrites the preferences; a home another account could have changed has
    to be removed first (``_remedy_for``).

    Raises:
        ConfigError: for the first check that fails, naming a level by its place in the home and the
            preferences file as such.
    """
    preferences = keychain_preferences_path(home)
    for label, path in (("its preferences directory", preferences.parent), ("its keychain", keychain)):
        if not _refuse_a_level_others_can_reach(label, path):
            raise ConfigError(f"{label} is missing; {_SIGN_IN_AGAIN}")
    try:
        status = os.lstat(preferences)
    except FileNotFoundError:
        # Why refused: without the file a new ``security`` process has no search list, so agy would not
        # find the login in this home's keychain. Signing in again writes it.
        raise ConfigError(f"its keychain preferences are missing; {_SIGN_IN_AGAIN}") from None
    except OSError as error:
        raise ConfigError(
            f"its keychain preferences cannot be examined ({type(error).__name__}); {_REMOVE_THE_HOME}"
        ) from None
    problem = (
        "it is not a regular file"
        if not stat.S_ISREG(status.st_mode)
        else what_lets_another_account_change(preferences)
    )
    if problem is not None:
        raise ConfigError(
            f"its keychain preferences could be changed by another account: {problem}; {_REMOVE_THE_HOME}"
        )
    if not _preferences_select_only(preferences, keychain):
        raise ConfigError(f"its keychain preferences select a keychain other than its own; {_SIGN_IN_AGAIN}")


def _refuse_a_way_to_the_keychain_another_account_can_change(home: Path, keychain: Path) -> bool:
    """Refuse a home whose path to its keychain is not private; report whether that path is all there.

    Checked before a missing keychain is taken for a signed-out home: a link or a directory another account
    controls in the way would otherwise read as nothing signed in. No directory above the home may let
    another account replace it, and the home, ``Library`` and ``Library/Keychains`` must each be private
    where they are there.

    Raises:
        ConfigError: for an ancestor (named by its path) or a level (by its place) that is not private.
    """
    ensure_no_ancestor_lets_another_account_replace(home)
    levels = (
        ("the standing home", home),
        ("its Library directory", keychain.parent.parent),
        ("its keychain directory", keychain.parent),
    )
    return all(_refuse_a_level_others_can_reach(label, path) for label, path in levels)


def _refuse_a_level_others_can_reach(label: str, path: Path) -> bool:
    """Refuse a level of the home that another account can reach; report whether it is there at all.

    Raises:
        ConfigError: if it is not private, or cannot be examined, saying what recovers it (``_remedy_for``).
    """
    try:
        problem = what_lets_another_account_access(path)
    except FileNotFoundError:
        return False
    except OSError as error:
        problem = f"it cannot be examined ({type(error).__name__})"
    if problem is not None:
        raise ConfigError(f"{label} is not private to this account: {problem}; {_remedy_for(path)}")
    return True


def _preferences_select_only(preferences: Path, keychain: Path) -> bool:
    """Report whether the keychain preferences name ``keychain`` and nothing else, as default and search list.

    ``security`` writes each keychain as ``DbName``, under ``~`` for the home and without the ``-db`` of
    the file's name. A preferences file that cannot be read, names no keychain to search or no default,
    or names any other keychain is not this home's: ``security`` would search, or default to, another
    keychain or none.
    """
    own_names = {
        f"~/Library/Keychains/{KEYCHAIN_FILE_NAME}",
        f"~/Library/Keychains/{KEYCHAIN_FILE_NAME.removesuffix('-db')}",
        str(keychain),
        str(keychain).removesuffix("-db"),
    }
    try:
        descriptor = os.open(preferences, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as handle:
            settings = plistlib.load(handle)
    except (OSError, ValueError, RecursionError, plistlib.InvalidFileException, ExpatError):
        return False
    if not isinstance(settings, dict):
        return False
    search_list = settings.get("DLDBSearchList")
    default = settings.get("DefaultKeychain")
    if not isinstance(search_list, list) or not search_list or not isinstance(default, list) or not default:
        return False
    entries = [*search_list, *default]
    return all(_names_one_of(entry, own_names) for entry in entries)


def _names_one_of(entry: object, names: set[str]) -> bool:
    """Report whether a keychain list entry is a dictionary whose ``DbName`` is text and one of ``names``."""
    if not isinstance(entry, dict):
        return False
    name = entry.get("DbName")
    return isinstance(name, str) and name in names


_SIGN_IN_AGAIN = "run `usagedash login` for it again"
_REMOVE_THE_HOME = "remove the standing home and run `usagedash login` for it again"


def _remedy_for(path: Path) -> str:
    """Say what recovers a level that is not private, as ``standing.prepare_home`` will treat it.

    Signing in again makes a level that other accounts can only read private. A level another account
    could have changed, or that cannot be examined, is one ``prepare_home`` refuses to trust, so the home
    has to be removed first.
    """
    try:
        changeable = what_lets_another_account_change(path)
    except ConfigError:
        return _REMOVE_THE_HOME
    return _SIGN_IN_AGAIN if changeable is None else _REMOVE_THE_HOME


def unlock_home_keychain(home: Path) -> None:
    """Unlock ``home``'s keychain, which macOS locks again on every restart.

    Before ``security`` runs, and before a missing keychain is taken for a signed-out home, the way to it
    must be private (``_refuse_a_way_to_the_keychain_another_account_can_change``): otherwise a link in
    the way would read as nothing signed in. Then the keychain must be this home's alone
    (``_keychain_is_present``), and everything that decides which keychain ``security`` uses must be too
    (``_refuse_a_keychain_another_account_can_reach``). The keychain's password is empty, so the token in
    it is only as private as they are, and a home listed by hand in the config was never prepared by
    ``usagedash login``. A refusal repairs nothing, and says what will.

    Of this function's refusals, only a home with no keychain yet is signed out. Every other failure is
    one to report: the keychain exists and may hold a working login.

    Raises:
        CredentialUnavailableError: if there is no keychain file. Signing in (``usagedash login``)
            creates it.
        ConfigError: if something other than a regular file, or a file with another hard link, is at
            the keychain's path; a directory above the home lets another account replace it; the
            keychain path, a level of the home, or the preferences file is missing, cannot be examined,
            or is not private; the preferences file is not a regular file, could be changed by another
            account, or names a keychain other than this home's; ``security`` cannot be run or does not
            finish; or the keychain will not unlock, in which case it has to be removed and the home
            signed in again.
    """
    keychain = keychain_path(home)
    if not _refuse_a_way_to_the_keychain_another_account_can_change(home, keychain) or not _keychain_is_present(
        keychain
    ):
        raise CredentialUnavailableError("this standing home has no keychain yet; run `usagedash login` for it")
    _refuse_a_keychain_another_account_can_reach(home, keychain)
    try:
        completed = _security(home, "unlock-keychain", "-p", KEYCHAIN_PASSWORD, str(keychain))
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ConfigError(f"cannot unlock this standing home's keychain: {type(error).__name__}") from None
    if completed.returncode != 0:
        raise ConfigError(
            f"this standing home's keychain would not unlock (security exited {completed.returncode}); "
            "remove it and sign in again"
        )
