"""只允許一個主迴圈：用 Windows 具名 mutex 當鎖。

以前綁 127.0.0.1:8799，但別的軟體用了這個埠、或 Hyper-V／WSL 開機時把它保留掉（Google Play 遊戲會用 Hyper-V），
都會綁不上，被誤判成「已經有另一個在執行」。mutex 跟網路無關；程式結束（含當機、被強制關掉）時 Windows 會自動收回。
"""
import ctypes
import socket
from ctypes import wintypes

NAME = "Global\\NinjaMeowAutoSkill.MainLoop"  # 整台電腦一個，跟以前綁埠一樣；別的帳號拿著時會是 ERROR_ACCESS_DENIED
LEGACY_PORT = 8799  # v2026.12.15 和更早的主迴圈綁這個埠當鎖
ERROR_FILE_NOT_FOUND, ERROR_ACCESS_DENIED, ERROR_ALREADY_EXISTS = 2, 5, 183
SYNCHRONIZE = 0x00100000

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_k32.CreateMutexW.restype = wintypes.HANDLE
_k32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k32.OpenMutexW.restype = wintypes.HANDLE
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.restype = wintypes.BOOL

_held = []  # 拿到的 handle 要一直留著到程式結束，被回收就等於放開


def _legacy_running():
    """舊版主迴圈（綁 8799、不 listen）還在跑：綁不上而且是「已被占用」（10048）、連線又連不上。
    被 Windows 保留（10013）或別的軟體在 listen 這個埠都不算。舊版都換掉後可以拿掉"""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", LEGACY_PORT))
        return False
    except OSError as e:
        if getattr(e, "winerror", None) != 10048:
            return False
    finally:
        s.close()
    try:
        socket.create_connection(("127.0.0.1", LEGACY_PORT), timeout=0.5).close()
        return False  # 連得上 = 別的軟體在用
    except OSError:
        return True


def acquire():
    """拿主迴圈的鎖：拿到回 True；已經有別的主迴圈拿著回 False"""
    if _legacy_running():
        return False
    h = _k32.CreateMutexW(None, False, NAME)
    err = ctypes.get_last_error()
    if not h:
        if err == ERROR_ACCESS_DENIED:  # 別的主迴圈用系統管理員身分開的：存在但打不開
            return False
        raise ctypes.WinError(err)
    if err == ERROR_ALREADY_EXISTS:
        _k32.CloseHandle(h)
        return False
    _held.append(h)
    return True


def held():
    """有沒有主迴圈正在跑（不拿鎖，只看看）"""
    h = _k32.OpenMutexW(SYNCHRONIZE, False, NAME)
    if h:
        _k32.CloseHandle(h)
        return True
    if ctypes.get_last_error() != ERROR_FILE_NOT_FOUND:  # 其他錯誤（例如沒權限）= 存在但打不開，當成有在跑
        return True
    return _legacy_running()
