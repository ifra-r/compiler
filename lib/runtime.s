# icc runtime for Linux x86-64, no libc. Hand written, GNU assembler, Intel syntax.
#
# Entry point plus the routines behind `likho`. Calling convention of these
# routines: value in eax (integers, chars) or xmm0 (float), nothing returned,
# every register except rbp and rsp may be clobbered. Each call prints a
# newline after the value.
    .intel_syntax noprefix
    .text

    .globl _start
_start:
    call fn_main
    mov edi, eax            # exit status = what main returned
    mov eax, 60             # sys_exit
    syscall

    .globl __icc_print_char
__icc_print_char:
    sub rsp, 16
    mov byte ptr [rsp], al
    mov byte ptr [rsp + 1], 10
    mov eax, 1              # sys_write
    mov edi, 1              # stdout
    mov rsi, rsp
    mov edx, 2
    syscall
    add rsp, 16
    ret

    .globl __icc_print_int
__icc_print_int:
    movsxd rax, eax
    xor r8d, r8d            # r8d = 1 when a minus sign is needed
    test rax, rax
    jns __icc_print_u64
    neg rax
    mov r8d, 1
    jmp __icc_print_u64

    .globl __icc_print_uint
__icc_print_uint:
    mov eax, eax
    xor r8d, r8d

# rax = unsigned value, r8d = minus sign flag. Digits are written backwards
# into a 32 byte stack buffer, newline last.
__icc_print_u64:
    sub rsp, 32
    lea rsi, [rsp + 31]
    mov byte ptr [rsi], 10
    mov ecx, 10
.Lu64_loop:
    xor edx, edx
    div rcx
    add dl, 48
    dec rsi
    mov byte ptr [rsi], dl
    test rax, rax
    jnz .Lu64_loop
    test r8d, r8d
    jz .Lu64_write
    dec rsi
    mov byte ptr [rsi], 45
.Lu64_write:
    lea rdx, [rsp + 32]
    sub rdx, rsi
    mov eax, 1
    mov edi, 1
    syscall
    add rsp, 32
    ret

# Prints a float as [-]integer.6 digits. Good for |x| below 2^63, which is
# plenty for a course compiler. No NaN or infinity handling.
    .globl __icc_print_float
__icc_print_float:
    sub rsp, 48
    movd eax, xmm0
    mov r8d, eax
    shr r8d, 31             # r8d = sign
    and eax, 0x7fffffff
    movd xmm0, eax          # xmm0 = |x|
    cvttss2si rax, xmm0     # integer part
    mov r9, rax
    cvtsi2ss xmm1, rax
    subss xmm0, xmm1        # fraction in [0, 1)
    mov ecx, 1000000
    cvtsi2ss xmm2, ecx
    mulss xmm0, xmm2
    cvtss2si edx, xmm0      # fraction digits, rounded to nearest
    cmp edx, 1000000
    jb .Lpf_ok
    sub edx, 1000000        # rounded up to 1.000000, carry into the integer part
    inc r9
.Lpf_ok:
    lea rsi, [rsp + 47]
    mov byte ptr [rsi], 10
    mov eax, edx
    mov ecx, 10
    mov r10d, 6
.Lpf_frac:
    xor edx, edx
    div ecx
    add dl, 48
    dec rsi
    mov byte ptr [rsi], dl
    dec r10d
    jnz .Lpf_frac
    dec rsi
    mov byte ptr [rsi], 46
    mov rax, r9
    mov ecx, 10
.Lpf_int:
    xor edx, edx
    div rcx
    add dl, 48
    dec rsi
    mov byte ptr [rsi], dl
    test rax, rax
    jnz .Lpf_int
    test r8d, r8d
    jz .Lpf_write
    dec rsi
    mov byte ptr [rsi], 45
.Lpf_write:
    lea rdx, [rsp + 48]
    sub rdx, rsi
    mov eax, 1
    mov edi, 1
    syscall
    add rsp, 48
    ret

    .section .note.GNU-stack,"",@progbits
