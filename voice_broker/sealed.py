"""The access token for the phone messages, as it lies on the disk. Windows encrypts it for the user's account
(DPAPI, part of Windows, so no password and no package is needed). Elsewhere it is a file only its owner can read.

This keeps the token out of a copied file, a backup or another account. It doesn't keep out a program that runs
under the same account: Windows opens it for every one of those, as it does for this one."""

import base64
import ctypes
from ctypes import wintypes
import os

from voice_broker import workflow

ENCRYPTS = os.name == "nt"
MARK = "windows-dpapi-1:"       # what an encrypted file begins with; the rest is base64
NO_QUESTIONS = 1                # CRYPTPROTECT_UI_FORBIDDEN: fail instead of showing a window


class Unreadable(OSError):
    """The token can't be encrypted or opened. Never says what is in it."""


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def _windows(function, data):
    """CryptProtectData or CryptUnprotectData: bytes in, bytes out."""
    call = getattr(ctypes.WinDLL("crypt32", use_last_error=True), function)
    blob, pointer = ctypes.POINTER(_Blob), ctypes.c_void_p
    call.argtypes, call.restype = [blob, pointer, blob, pointer, pointer, wintypes.DWORD, blob], wintypes.BOOL
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes, free.restype = [pointer], pointer
    given, made = ctypes.create_string_buffer(data, len(data)), _Blob()
    if not call(_Blob(len(data), ctypes.addressof(given)), None, None, None, None, NO_QUESTIONS, made):
        raise Unreadable(f"{function} failed with {ctypes.get_last_error()}")
    try:
        return ctypes.string_at(made.data, made.size)
    finally:
        free(made.data)


def closed(token):
    """What goes into the file."""
    if not ENCRYPTS:
        return token
    text = MARK + base64.b64encode(_windows("CryptProtectData", token.encode())).decode()
    if opened(text) != token:       # before anything relies on it
        raise Unreadable("Windows gave back something else")
    return text


def opened(text):
    """The token in the text of a file, encrypted or, from an earlier version or another system, not."""
    if not text.startswith(MARK):
        if not text.strip():
            raise Unreadable("empty")
        return text.strip()
    if not ENCRYPTS:
        raise Unreadable("encrypted by Windows")
    try:
        return _windows("CryptUnprotectData", base64.b64decode(text[len(MARK):].strip(), validate=True)).decode()
    except ValueError:              # damaged; the error itself would quote it
        raise Unreadable("damaged") from None


def text_of(path):
    try:
        return path.read_text(encoding="utf-8-sig")     # some editors begin a file with a mark of their own
    except UnicodeDecodeError:
        raise Unreadable("not a text") from None


def read(path):
    return opened(text_of(path))


def encrypted(path):
    """For the settings page: whether Windows has encrypted the file. None if there is none."""
    try:
        return text_of(path).startswith(MARK)
    except FileNotFoundError:
        return None
    except OSError:
        return False


def renew(path):
    """Encrypt what an earlier version, or the owner by hand, saved readable. The old file stays until the new one is
    complete. True if there is nothing left to do."""
    text = text_of(path)
    if ENCRYPTS and not text.startswith(MARK):
        try:
            workflow.write_private(path, closed(opened(text)))
        except OSError:
            return False
    return True
