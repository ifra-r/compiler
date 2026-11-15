# compiler
Pretty much what you'd expect.

A compiler for **citu**, a small statically typed language with Urdu flavoured keywords. Built in phases: specification, lexer and parser, semantic analysis, two code generators, two optimizers, executable creation, and a linker.
Every module is a separate program that reads one file and writes one file. Modules never call each other or share memory, so every intermediate result is a readable JSON file.

## A taste of citu

```
kaam int32 main() {
    int32 i;

    i meindalo 0;
    jabtak (i < 3) {
        likho(i);
        i meindalo i + 1;
    }
    wapis 0;
}
```

## Repository layout

| Path | Contents |
|---|---|
| `src/` | compiler source, one folder per module plus `common/` |
| `lib/` | citu runtime library |
| `bin/` | built programs |
| `docs/spec/` | specification and design documents |
| `examples/` | the three demonstration programs |
| `tests/` | unit tests and golden files |
| `build/` | generated intermediate files (ignored by git) |

## Documents

1. [Decision log](docs/spec/00_decision_log.md): every design choice, the options, and why
2. [citu language specification](docs/spec/01_citu_language_spec.md): tokens, grammar, semantic rules
3. [Data structures](docs/spec/02_data_structures.md): symbol table, tokens, AST, quadruples
4. [Intermediate file formats](docs/spec/03_intermediate_formats.md): layout, JSON schemas, worked example

## Example programs

| File | Shows |
|---|---|
| `examples/01_basics.citu` | types, arrays, loops, if and else if, break, logical operators |
| `examples/02_structs.citu` | structs, nested structs, arrays of structs, functions |
| `examples/03_main.citu` + `examples/03_lib.citu` | recursion, prototypes, separate compilation and linking |

## Usage (planned)

```
icc 03_main.citu 03_lib.citu -o prog
```

## Status

Phase 1: specification and design (this repository state).