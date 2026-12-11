"""What optimizer 2 knows about the machine it tunes for.

`detect()` reads /proc/cpuinfo, so the result describes the computer icc runs
on. Every knob has a conservative default that is correct for any x86-64 CPU;
the detected values only switch a few tricks on or off. Tests use `GENERIC`
or hand built profiles so they behave the same on every machine.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class CpuProfile:
    name: str
    vendor: str = "generic"
    callee_saved: tuple = ("rbx", "r12", "r13", "r14", "r15")   # registers a function may keep values in
    scratch_gpr: tuple = ("r8", "r9", "r10", "r11")             # free caller saved registers
    scratch_xmm: tuple = ("xmm2", "xmm3", "xmm4", "xmm5", "xmm6", "xmm7")
    align_functions: int = 4          # log2 of the alignment of function entries
    align_loops: int = 4              # log2 of the alignment of loop heads, 0 = off
    loop_max_skip: int = 10           # do not pad a loop head with more bytes than this
    zero_idiom: bool = True           # xor r, r instead of mov r, 0
    fast_lea: bool = True             # multiply by 3, 5, 9 with lea instead of imul
    break_cvt_dependency: bool = False  # zero an xmm register before cvtsi2ss writes its low lane


GENERIC = CpuProfile("generic x86-64")


def detect(path="/proc/cpuinfo") -> CpuProfile:
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return GENERIC
    info = {}
    for line in text.split("\n\n")[0].splitlines():
        key, _, value = line.partition(":")
        info[key.strip()] = value.strip()
    vendor = info.get("vendor_id", "generic")
    model = info.get("model name", "") or vendor
    flags = set(info.get("flags", "").split())
    modern = "sse4_2" in flags and "atom" not in model.lower()
    known = vendor in ("GenuineIntel", "AuthenticAMD")
    return CpuProfile(name=model, vendor=vendor, fast_lea=modern, break_cvt_dependency=known and modern)