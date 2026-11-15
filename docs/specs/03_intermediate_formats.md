# icc intermediate file formats

"File format" has two meanings in this project, and this document covers both:

1. **File system layout:** which files exist on disk, where, and in what order they are produced (sections 1 and 2).
2. **File content format:** what is written inside each intermediate file (sections 3 to 5).

Every intermediate file is JSON, so a human can open and read it. The only exception is the final executable (section 6).

---

## 1. Repository layout

```
icc/
  README.md
  Makefile              build system (to be chosen)
  bin/                  built programs: icc, icc-lex, icc-parse, ...
  src/
    common/             JSON reader and writer, shared data structures, diagnostics
    lexer/  parser/  semantic/  codegen1/  optimizer1/
    codegen2/  optimizer2/  assembler/  linker/  driver/
  lib/                  citu runtime library (support code for likho)
  docs/spec/            these documents
  examples/             the three citu programs
  tests/                unit tests and golden files (expected outputs)
  build/                generated intermediate files, ignored by git
```

## 2. Build directory and module pipeline

For a source file `name.citu`, the files are produced in `build/name/`:

| Step | Program | Reads | Writes | Format id |
|---|---|---|---|---|
| 1 | `icc-lex` | `name.citu` | `name.tokens.json` | `icc-tokens` |
| 2 | `icc-parse` | `name.tokens.json` | `name.ast.json` | `icc-ast` |
| 3 | `icc-sema` | `name.ast.json` | `name.ast.annotated.json`, `name.symtab.json` | `icc-ast-annotated`, `icc-symtab` |
| 4 | `icc-cg1` | annotated AST, symtab | `name.tac.json` | `icc-tac` |
| 5 | `icc-opt1` | `name.tac.json` | `name.tac.opt.json` | `icc-tac` (with `"optimized": true`) |
| 6 | `icc-cg2` | `name.tac.opt.json` | `name.asm.json` | `icc-asm` |
| 7 | `icc-opt2` | `name.asm.json` | `name.asm.opt.json` | `icc-asm` (with `"optimized": true`) |
| 8 | `icc-asm` | `name.asm.opt.json` | `name.obj.json` | `icc-obj` |
| 9 | `icc-ld` | all `*.obj.json`, runtime from `lib/` | executable, `name.map.json` | binary, `icc-map` |

Coordination rules:

- Every program reads files and writes files. It never calls the next program and never hands data over in memory.
- The driver `icc` runs the programs one after another. A step starts only after the previous one has exited and its file is fully written.
- A program needs only the path to its input file(s). It knows nothing about the other modules.
- Files for different source files are independent, so each `.citu` file is compiled separately and only step 9 sees them together.

Command line (like gcc):

```
icc a.citu b.citu -o prog         compile each file separately, then link
icc -c a.citu                     stop after step 8 (object file only)
icc -S a.citu                     stop after step 7 (assembly only)
icc --emit=tokens a.citu          stop after the named stage
icc -O0 | -O1 | -O2               choose how many optimization steps run
icc --keep-temps ...              keep build/ files (default while developing)
```

---

## 3. Common envelope

Every JSON file starts with the same fields:

```json
{
  "format": "icc-tokens",
  "version": 1,
  "source": "tiny.citu",
  "stage": "lexer",
  "status": "ok",
  "diagnostics": [],
  "...payload...": "..."
}
```

| Field | Meaning |
|---|---|
| `format` | which kind of file this is (the reader refuses anything else) |
| `version` | format version number |
| `source` | the original `.citu` file |
| `stage` | which module wrote it |
| `status` | `ok` or `error`. The next module refuses a file that is not `ok` |
| `diagnostics` | list of `{severity, code, message, file, line, col}` |

---

## 4. Worked example

All files below come from this small program, `tiny.citu`:

```
int32 g;

kaam int32 main() {
    int32 x;
    x meindalo 2 + 3 * g;
    agar (x > 5) {
        likho(x);
    }
    wapis 0;
}
```

### 4.1 `tiny.tokens.json` (lexer output, one token per line, 38 tokens)

```json
{
  "format": "icc-tokens", "version": 1, "source": "tiny.citu", "stage": "lexer",
  "status": "ok", "diagnostics": [],
  "tokens": [
    {"kind":"INT32","lexeme":"int32","line":1,"col":1},
    {"kind":"ID","lexeme":"g","line":1,"col":7},
    {"kind":"SEMI","lexeme":";","line":1,"col":8},
    {"kind":"KAAM","lexeme":"kaam","line":3,"col":1},
    {"kind":"INT32","lexeme":"int32","line":3,"col":6},
    {"kind":"ID","lexeme":"main","line":3,"col":12},
    {"kind":"LPAREN","lexeme":"(","line":3,"col":16},
    {"kind":"RPAREN","lexeme":")","line":3,"col":17},
    {"kind":"LBRACE","lexeme":"{","line":3,"col":19},
    {"kind":"INT32","lexeme":"int32","line":4,"col":5},
    {"kind":"ID","lexeme":"x","line":4,"col":11},
    {"kind":"SEMI","lexeme":";","line":4,"col":12},
    {"kind":"ID","lexeme":"x","line":5,"col":5},
    {"kind":"MEINDALO","lexeme":"meindalo","line":5,"col":7},
    {"kind":"NUM","lexeme":"2","line":5,"col":16,"value":2},
    {"kind":"PLUS","lexeme":"+","line":5,"col":18},
    {"kind":"NUM","lexeme":"3","line":5,"col":20,"value":3},
    {"kind":"STAR","lexeme":"*","line":5,"col":22},
    {"kind":"ID","lexeme":"g","line":5,"col":24},
    {"kind":"SEMI","lexeme":";","line":5,"col":25},
    {"kind":"AGAR","lexeme":"agar","line":6,"col":5},
    {"kind":"LPAREN","lexeme":"(","line":6,"col":10},
    {"kind":"ID","lexeme":"x","line":6,"col":11},
    {"kind":"GT","lexeme":">","line":6,"col":13},
    {"kind":"NUM","lexeme":"5","line":6,"col":15,"value":5},
    {"kind":"RPAREN","lexeme":")","line":6,"col":16},
    {"kind":"LBRACE","lexeme":"{","line":6,"col":18},
    {"kind":"LIKHO","lexeme":"likho","line":7,"col":9},
    {"kind":"LPAREN","lexeme":"(","line":7,"col":14},
    {"kind":"ID","lexeme":"x","line":7,"col":15},
    {"kind":"RPAREN","lexeme":")","line":7,"col":16},
    {"kind":"SEMI","lexeme":";","line":7,"col":17},
    {"kind":"RBRACE","lexeme":"}","line":8,"col":5},
    {"kind":"WAPIS","lexeme":"wapis","line":9,"col":5},
    {"kind":"NUM","lexeme":"0","line":9,"col":11,"value":0},
    {"kind":"SEMI","lexeme":";","line":9,"col":12},
    {"kind":"RBRACE","lexeme":"}","line":10,"col":1},
    {"kind":"EOF","lexeme":"","line":11,"col":1}
  ]
}
```

Token fields: `kind` (one of the 47 kinds), `lexeme` (exact source text), `line`, `col`, and `value` only for `NUM`, `FNUM`, `CHR`.

### 4.2 `tiny.ast.json` (parser output)

```json
{
  "format": "icc-ast", "version": 1, "source": "tiny.citu", "stage": "parser",
  "status": "ok", "diagnostics": [],
  "ast": {
    "node": "Program", "line": 1,
    "globals": [
      {"node":"GlobalVar","line":1,"name":"g","type":{"base":"int32"},"array":null}
    ],
    "functions": [
      {"node":"Function","line":3,"name":"main","ret":"int32","params":[],
       "body": {"node":"Block","line":3,
         "decls": [
           {"node":"VarDecl","line":4,"name":"x","type":{"base":"int32"},"array":null}
         ],
         "stmts": [
           {"node":"Assign","line":5,
            "target":{"node":"Ref","name":"x","index":null,"member":null},
            "value":{"node":"BinOp","op":"+",
              "left":{"node":"IntLit","value":2},
              "right":{"node":"BinOp","op":"*",
                "left":{"node":"IntLit","value":3},
                "right":{"node":"Ref","name":"g","index":null,"member":null}}}},
           {"node":"If","line":6,
            "cond":{"node":"Cmp","op":">",
              "left":{"node":"Ref","name":"x","index":null,"member":null},
              "right":{"node":"IntLit","value":5}},
            "then":{"node":"Block","line":6,"decls":[],"stmts":[
              {"node":"Print","line":7,
               "value":{"node":"Ref","name":"x","index":null,"member":null}}]},
            "else":null},
           {"node":"Return","line":9,"value":{"node":"IntLit","value":0}}
         ]}}
    ]
  }
}
```

The full list of node types and their fields is in `02_data_structures.md` section 4. Other nodes follow the same style, for example a struct member access `roster[i].marks[j]`:

```json
{"node":"Ref","name":"roster","index":{"node":"Ref","name":"i","index":null,"member":null},
 "member":{"name":"marks","index":{"node":"Ref","name":"j","index":null,"member":null},"member":null}}
```

A logical condition `a < 1 aur nahi b = 2`:

```json
{"node":"Logical","op":"aur",
 "left":{"node":"Cmp","op":"<","left":{"node":"Ref","name":"a","index":null,"member":null},"right":{"node":"IntLit","value":1}},
 "right":{"node":"Not","operand":{"node":"Cmp","op":"=","left":{"node":"Ref","name":"b","index":null,"member":null},"right":{"node":"IntLit","value":2}}}}
```

### 4.3 `tiny.ast.annotated.json` (semantic output, part 1)

Same tree with `type` on every expression, `sym` on names, and `scope` on blocks. The `Assign` statement of the example becomes:

```json
{"node":"Assign","line":5,
 "target":{"node":"Ref","name":"x","sym":2,"type":"int32","index":null,"member":null},
 "value":{"node":"BinOp","op":"+","type":"int32",
   "left":{"node":"IntLit","value":2,"type":"int32"},
   "right":{"node":"BinOp","op":"*","type":"int32",
     "left":{"node":"IntLit","value":3,"type":"int32"},
     "right":{"node":"Ref","name":"g","sym":0,"type":"int32","index":null,"member":null}}}}
```

The function body block gets `"scope":1`, the `agar` block gets `"scope":2`. An inserted conversion, for example reading an `int16` variable `s` in an `int32` expression, looks like:

```json
{"node":"Convert","from":"int16","to":"int32","type":"int32",
 "operand":{"node":"Ref","name":"s","sym":5,"type":"int16","index":null,"member":null}}
```

### 4.4 `tiny.symtab.json` (semantic output, part 2)

```json
{
  "format": "icc-symtab", "version": 1, "source": "tiny.citu", "stage": "semantic",
  "status": "ok", "diagnostics": [],
  "structs": [],
  "scopes": [
    {"id":0,"parent":null,"kind":"global","owner":null},
    {"id":1,"parent":0,"kind":"function","owner":"main"},
    {"id":2,"parent":1,"kind":"block","owner":"if@6"}
  ],
  "symbols": [
    {"id":0,"name":"g","kind":"var","type":{"base":"int32"},"count":null,"scope":0,"linkage":"export","line":1},
    {"id":1,"name":"main","kind":"func","ret":"int32","params":[],"scope":0,"linkage":"export","defined":true,"line":3},
    {"id":2,"name":"x","kind":"var","type":{"base":"int32"},"count":null,"scope":1,"linkage":"local","line":4}
  ]
}
```

A struct entry looks like this:

```json
{"name":"Point","size":8,"align":4,
 "fields":[{"name":"x","type":{"base":"int32"},"count":null,"offset":0},
           {"name":"y","type":{"base":"int32"},"count":null,"offset":4}]}
```

### 4.5 `tiny.tac.json` (codegen 1 output, quadruples)

```json
{
  "format": "icc-tac", "version": 1, "source": "tiny.citu", "stage": "codegen1",
  "status": "ok", "optimized": false, "diagnostics": [],
  "structs": [],
  "globals": [{"sym":"g#0","type":"int32","count":1,"linkage":"export"}],
  "prototypes": [],
  "functions": [
    {"name":"main","sym":"main#1","ret":"int32","params":[],
     "locals":[{"sym":"x#2","type":"int32","count":1}],
     "code":[
       {"op":"mul","type":"int32","arg1":"3","arg2":"g#0","result":"t1"},
       {"op":"add","type":"int32","arg1":"2","arg2":"t1","result":"t2"},
       {"op":"assign","type":"int32","arg1":"t2","arg2":null,"result":"x#2"},
       {"op":"ifle","type":"int32","arg1":"x#2","arg2":"5","result":"L1"},
       {"op":"print","type":"int32","arg1":"x#2","arg2":null,"result":null},
       {"op":"label","type":null,"arg1":null,"arg2":null,"result":"L1"},
       {"op":"ret","type":"int32","arg1":"0","arg2":null,"result":null}
     ]}
  ]
}
```

Reading it: multiply 3 by `g`, add 2, store into `x`. If `x <= 5`, jump over the print (the condition is flipped so the true branch falls through). Otherwise print `x`. Then return 0.

Optimizer 1 reads this file and writes `tiny.tac.opt.json` in the same format with `"optimized": true` (for example with constant folding applied and dead quads removed).

Short circuit example: `agar (a < 1 ya b > 2) { ... }` compiles to jumps and labels only:

```
iflt a 1 -> Ltrue
ifgt b 2 -> Ltrue
jump -> Lfalse
label Ltrue
  ...body...
label Lfalse
```

### 4.6 Assembly, object and link map

The assembly format (`icc-asm`) holds a `target`, a `data` list and a `text` list of labels and instructions:

```json
{
  "format": "icc-asm", "version": 1, "source": "tiny.citu", "stage": "codegen2",
  "status": "ok", "optimized": false, "diagnostics": [],
  "target": {"isa":"x86-64","syntax":"intel","os":"TBD"},
  "data": [{"label":"g","size":4,"count":1,"init":0,"linkage":"export"}],
  "text": [
    {"label":"main","linkage":"export"},
    {"op":"push","args":["rbp"]},
    {"op":"mov","args":["rbp","rsp"],"comment":"standard frame setup"}
  ]
}
```

The instruction names above are only an illustration. The real instruction set is fixed once the target machine is chosen (see open items in `00_decision_log.md`).

The object file (`icc-obj`) holds machine code bytes as readable hex, a symbol list, and relocation records that the linker patches:

```json
{
  "format": "icc-obj", "version": 1, "source": "tiny.citu", "stage": "assembler",
  "status": "ok", "diagnostics": [],
  "target": {"isa":"x86-64","os":"TBD"},
  "sections": [
    {"name":".text","size":24,"hex":"55 48 89 e5 ..."},
    {"name":".data","size":4,"hex":"00 00 00 00"}
  ],
  "symbols": [
    {"name":"main","section":".text","offset":0,"binding":"global","sig":"int32()"},
    {"name":"g","section":".data","offset":0,"binding":"global","sig":"int32"},
    {"name":"factorial","section":null,"offset":null,"binding":"undefined","sig":"int32(int32)"}
  ],
  "relocations": [
    {"section":".text","offset":17,"symbol":"factorial","type":"rel32","addend":-4}
  ]
}
```

The linker reads every object file in command line order, merges the sections, matches each `undefined` symbol with a `global` one (comparing `sig`), patches the relocations, adds the runtime from `lib/`, and writes the executable and a readable link map:

```json
{
  "format": "icc-map", "version": 1, "stage": "linker", "status": "ok", "diagnostics": [],
  "inputs": ["03_main.obj.json", "03_lib.obj.json", "lib/runtime.obj.json"],
  "symbols": [{"name":"main","address":"0x1000","from":"03_main.obj.json"}],
  "entry": "main"
}
```

---

## 5. Error files

When a module finds an error it still writes its output file, but with `"status":"error"`, the diagnostics, and no payload. Example from the lexer:

```json
{
  "format": "icc-tokens", "version": 1, "source": "bad.citu", "stage": "lexer",
  "status": "error",
  "diagnostics": [
    {"severity":"error","code":"LEX005","message":"classes are not supported in citu",
     "file":"bad.citu","line":3,"col":1}
  ],
  "tokens": []
}
```

The driver stops the pipeline and prints the diagnostics. The error code lists are in `01_citu_language_spec.md` (LEX, PAR, SEM) and the linker adds LNK001 to LNK004.

## 6. The one binary file

The executable is not JSON, because the operating system has to load and run it directly. It is justified by necessity: a JSON file cannot be executed. To stay inspectable, the linker also writes the readable link map beside it, and every file before it in the pipeline can be opened in a text editor.

## 7. Golden files

When the modules are implemented, the expected output of every stage for the three example programs is stored in `tests/golden/`. Each stage is tested by running it on the previous golden file and comparing its output with the next one.
