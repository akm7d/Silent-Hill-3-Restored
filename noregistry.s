# Source for the code in sh3_noregistry.py. Replaces the registry lookup that returns
# the "data", "movie", "sound" or "save" folder.
#   as --32 -mmnemonic=intel -msyntax=intel -mnaked-reg --defsym GAME=1 noregistry.s -o out.o    (sh3.exe)
#   as --32 -mmnemonic=intel -msyntax=intel -mnaked-reg --defsym GAME=0 noregistry.s -o out.o    (SH3Config.exe)
# ld -m elf_i386 -Ttext=$ORIGIN --oformat binary --defsym MALLOC=... out.o
#
# In:  value name (sh3.exe: eax, SH3Config.exe: first stack argument).
# Out: eax = malloc'd path ending in a backslash, or 0. Callers cache it and never free it.
# ebx, esi, edi, ebp are preserved, as in the original.
.intel_syntax noprefix
.if GAME
  .set GetModuleFileNameA, 0x68a1b4
  .set GetFullPathNameA,   0x68a1b0
  .set SAVE_NAME,          0x69887c      # "save"
.else
  .set GetModuleFileNameA, 0x426224
  .set GetFullPathNameA,   0x426228
  .set SAVE_NAME,          0x427294      # "save"
.endif
.set SIZE, 0x400                         # room for each path
.globl _start
_start:
    push ebx
    push esi
    push edi
.if GAME
    mov ebx, eax
.else
    mov ebx, [esp+16]
.endif
    push SIZE*2+16                       # result first, scratch second
    call MALLOC
    add esp, 4
    test eax, eax
    je done
    mov esi, eax
    lea edi, [esi+SIZE+16]
    push SIZE
    push edi
    push 0
    call dword ptr ds:[GetModuleFileNameA]
    test eax, eax
    je fail
    cmp eax, SIZE                        # truncated
    jae fail
    push 0                               # GetFullPathNameA finds the file name part,
    push esp                             # which is safe for double-byte code pages
    push esi
    push SIZE
    push edi
    call dword ptr ds:[GetFullPathNameA]
    pop edx                              # start of "sh3.exe"
    test eax, eax
    je fail
    cmp eax, SIZE
    jae fail
    test edx, edx
    je fail
    mov byte ptr [edx], 0
    cmp ebx, SAVE_NAME
    jne ok
    mov dword ptr [edx], 0x65766173      # "save"
    mov dword ptr [edx+4], 0x61746164    # "data"
    mov word ptr [edx+8], 0x005c         # "\"
ok:
    mov eax, esi
done:
    pop edi
    pop esi
    pop ebx
    ret
fail:
    xor eax, eax                         # leaks one small block, then the game reports the error
    jmp done
