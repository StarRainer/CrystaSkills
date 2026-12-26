"""Keep Windows workers in the same job even after the engine wrapper exits."""

import ctypes
import os
import sys
from ctypes.wintypes import HANDLE


if __name__ == "__main__":
    # Wait for the parent to assign this launcher to its job before starting any engine code.
    import subprocess

    if os.read(0, 1) != b"+":
        sys.exit(1)
    sys.exit(subprocess.call(sys.argv[1:]))


kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateJobObjectW.restype = HANDLE
kernel.OpenProcess.restype = HANDLE
kernel.AssignProcessToJobObject.argtypes = (HANDLE, HANDLE)
kernel.TerminateJobObject.argtypes = (HANDLE, ctypes.c_uint)
kernel.CloseHandle.argtypes = (HANDLE,)
PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001


def attach(pid):
    """Assign the engine before sending it any requests. Children inherit the job."""
    process = kernel.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        job = kernel.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.AssignProcessToJobObject(job, process):
            error = ctypes.get_last_error()
            kernel.CloseHandle(job)
            raise ctypes.WinError(error)
        return job
    finally:
        kernel.CloseHandle(process)


def terminate(job):
    try:
        if not kernel.TerminateJobObject(job, 1):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(job)
