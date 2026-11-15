# icc design decision log

This log records every design choice for the citu language and the icc compiler: the options we looked at, the pros and cons of each, what i picked, and why.   
References: Aho, Lam, Sethi, Ullman, *Compilers: Principles, Techniques, and Tools* (the Dragon Book, 2nd edition), plus the other sources named in each entry.

Status: phase 1 (specification and design).    
---

## Language decisions

### DL-01 Keyword names
- **Choice:** keep `warna` (else), `kaam` (function), `wapis` (return), `dhancha` (struct), `khali` (void), `likho` (print). Added `aur` (and), `ya` (or), `nahi` (not), `bahar` (extern) later, to match the same style as the original `agar`, `jabtak`, `nikal`, `meindalo`.
- **Why:** one consistent word family, easy to read, and no clash with C keywords.

### DL-02 Where declarations go
| Option | Pros | Cons |
|---|---|---|
| A. Top of every block | Braces create real scopes, so nested symbol tables are worth building. Matches the rule that braces "must be in scope". | Slightly more grammar and symbol table work. |
| B. Top of function only | Simpler, one scope per function. | Braces inside loops and ifs would carry no scope. |

- **Choice:** A.
- **Why:** the project requires braces in every scope, so scopes should mean something. A block is "declarations first, then statements" (Dragon 2.7 shows nested scopes).

### DL-03 Expression operators
| Option | Pros | Cons |
|---|---|---|
| A. Only `+ -` | Tiny grammar. | Unrealistic programs, nothing for the hardware optimizer to improve. |
| B. Add `* / %` and unary minus | Realistic programs. Later optimizations like turning `x*2` into a shift become possible. | One more precedence level (Dragon 2.2), division by zero to handle. |

- **Choice:** B.

### DL-04 Conditions
| Option | Pros | Cons |
|---|---|---|
| A. One comparison with `= < >` | Simplest. | Awkward for normal code. |
| B. Add `<= >= !=` | Cheap and very useful. | None of note. |
| C. Add `aur`, `ya`, `nahi` | Real programs, and short circuit code generation is a good Dragon topic (6.6, 6.7). | Harder code generation. |

- **Choice:** B and C.
- **Trade-off we accepted:** extra parentheses inside a condition are not allowed (`agar ((a < b) aur c = d)` is an error). Allowing them would make `( Expr )` and `( Cond )` start the same way, which breaks one-token-lookahead (LL(1)) parsing. Precedence (`nahi`, then `aur`, then `ya`) removes most of the need for grouping. Nested `agar` covers the rest.
- **Evaluation:** `aur` and `ya` short circuit. The right side is not evaluated when the left side already decides the result.

### DL-05 `else if`
| Option | Pros | Cons |
|---|---|---|
| A. Not allowed, nest `warna { agar ... }` | Smallest grammar. | Deeply nested code. |
| B. Allow `warna agar (...) { }` | Nicer programs, still braced, still LL(1). | One more rule to explain. |

- **Choice:** B.
- **Why it respects the brace rule:** every body in the chain is still a braced block. A brace-less body is still a syntax error.

### DL-06 Output
| Option | Pros | Cons |
|---|---|---|
| A. `likho` keyword statement | Simplest grammar. Codegen can still lower it to a call into the runtime in `lib/`, so the linker has real work. | Print is special-cased in every phase. |
| B. Normal library function | Most "real compiler" feel. | Needs the linking story settled first. |

- **Choice:** A.

### DL-07 Prototypes and linking scope
| Option | Pros | Cons |
|---|---|---|
| A. Only functions linkable, globals private per file | Simple linker. | Smaller linking demo. |
| B. Globals linkable too (via `bahar`) | Fuller linking demo. | One extra keyword and more linker work. |

- **Choice:** B. Function prototypes (declaration without body) are part of the language so separate compilation works.
- **Rules:** every global variable and function defined in a file is exported. `bahar` imports a global from another file. A prototype imports a function. Struct definitions are not shared across files in v1 (no headers), so `bahar` works for simple types and arrays only. Program 3 (`03_main.citu` plus `03_lib.citu`) demonstrates this.

### DL-08 Type conversion rules (DEFAULT)
- Integer literal type: `int32` if it fits, else `uint32` if it fits, else error.
- Binary operations: operands narrower than 32 bits are promoted to `int32`. Result is `float` if either side is `float`, else `uint32` if either side is `uint32`, else `int32`. (Same idea as the usual arithmetic conversions in C, Dragon 6.5.2 shows the widening hierarchy.)
- Assignment: integer to integer is allowed with truncation (warning when it can lose data). Integer to float is allowed. Float to integer is an error (the language has no casts).
- The semantic phase inserts explicit `Convert` nodes so later phases never guess.

### DL-09 Other small defaults (DEFAULT)
Globals start at zero, locals are undefined until assigned. No initializer in a declaration (as in the original grammar). Structs cannot be passed, returned, or assigned as a whole. A non-`khali` function must end with a top-level `wapis`. Comments are `//` and `/* */` (not nested). Constant array index out of range and constant zero divisor are compile errors.

---

## Data structure decisions

### DL-10 Symbol table
| Option | Pros | Cons |
|---|---|---|
| A. One hash table per scope, chained to parent (Dragon 2.7) | Simple, easy to write per scope. | Lookup walks the chain. |
| B. One global table with push and pop on scope entry and exit | Fast lookup. | Scope info vanishes after exit, needs snapshots. |
| C. Flat table keyed by (scope id, name) with parent links, built once and kept | Survives into codegen, easiest to serialize to a file. | Slightly less textbook. |

- **Choice:** C.
- **Why:** each module only talks through files, so the table must be easy to write out and read back whole. A flat table with ids is exactly that.

### DL-11 Token list
- **Choice:** array of tokens (kind, lexeme, line, column, value).
- **Why:** parsing is sequential with small lookahead, so an array with an index is the simplest and fastest structure.

### DL-12 Tree representation
| Option | Pros | Cons |
|---|---|---|
| Parse tree | Mirrors the grammar. | Noisy, large. |
| AST | Compact. | Needs type info added later. |
| AST, then annotated AST | Parser writes a clean AST. Semantic analysis writes a second file with types and symbol links added. | Two tree files. |

- **Choice:** AST followed by an annotated AST (Dragon 5.3, 6.1).
- **Why:** it keeps the parser and the semantic analyzer cleanly separated, and each stage has its own readable file.

### DL-13 Intermediate code
| Option | Pros | Cons |
|---|---|---|
| Quadruples | Four named fields, easy to read, easy to move or delete instructions during optimization. | A bit more space than triples. |
| Triples | Compact. | Reordering breaks references, awkward for optimizers. |
| Indirect triples | Reorderable. | Extra indirection to read. |
| Stack code, SSA | Other styles. | Not chosen: stack code hides data flow, SSA is more than this project needs. |

- **Choice:** quadruples (Dragon 6.2).

---

## File and pipeline decisions

### DL-14 Intermediate file format
| Format | Pros | Cons |
|---|---|---|
| Line-based fields | Easiest to read and write. | Awkward for trees. |
| Indented text | Readable trees. | Custom reader needs care. |
| S-expressions | Natural nesting, tiny parser. | Unfamiliar. |
| JSON | Familiar, handles nesting and flat data with one format, diffs well in git. | Needs a JSON reader (library or hand-written), a bit verbose. |
| XML | Handles nesting. | Verbose, no real benefit here. |

- **Choice:** JSON for every stage that is meant to be read.
- **Mitigations:** one token per line and one quad per line so files stay easy to read and diff. A common envelope (format id, version, status, diagnostics) on every file.
- **One exception:** the final executable is a real binary because the operating system must be able to run it. A readable JSON link map is written beside it.

### DL-15 Pipeline order and coordination
- **Order:** lexer, parser, semantic analysis, codegen 1 (AST to quadruples), optimizer 1 (quadruples to quadruples, hardware independent), codegen 2 (quadruples to assembly), optimizer 2 (assembly to assembly, hardware dependent), assembler (object file), linker (executable).
- **Note to confirm:** the original module list had codegen 2 before the optimizers. Optimizer 1 was placed before codegen 2 because machine independent optimizations (Dragon ch. 9) work best on quadruples, not assembly. Swap if you disagree.
- **Coordination:** every module is its own program. It reads one file, writes one file, and exits. It never calls or loads the next module. A driver program (`icc`) runs the modules one after another and passes only file paths between them.

---

## Open items for later phases
- Implementation language for the compiler.
- Target machine and operating system (assumed x86-64 on the author's laptop, OS to be confirmed). This decides the assembly syntax, the executable format (ELF or PE), and what "hardware optimization" means.
- Whether the assembler is written by us or an existing one is called.
- JSON reader: use a library or write our own.