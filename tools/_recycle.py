# -*- coding: utf-8 -*-
"""一次性清理助手：把文件/目录移入 Windows 回收站（FOF_ALLOWUNDO，可恢复）。

用完即删，不属于项目本体。
"""
import ctypes
import os
import sys
from ctypes import wintypes


class SHFILEOPSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    ]


FO_DELETE = 0x03
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOCONFIRMMKDIR = 0x0200
FOF_NOERRORUI = 0x0400

_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCT)]
_shell32.SHFileOperationW.restype = ctypes.c_int


def recycle(path: str) -> int:
    op = SHFILEOPSTRUCT()
    op.wFunc = FO_DELETE
    op.pFrom = os.path.abspath(path) + "\0\0"
    op.fFlags = (FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT
                 | FOF_NOERRORUI | FOF_NOCONFIRMMKDIR)
    return _shell32.SHFileOperationW(ctypes.byref(op))


def main(paths):
    fail = 0
    for p in paths:
        if not os.path.exists(p):
            print(f"  跳过（不存在）: {p}")
            continue
        rc = recycle(p)
        gone = not os.path.exists(p)
        if not gone or rc != 0:
            fail += 1
        print(f"  [{'OK ' if gone and rc == 0 else 'FAIL'}] {p}  rc={rc}")
    print("失败数:", fail)
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
