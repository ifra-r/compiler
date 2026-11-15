# icc data structures

This document defines the in-memory data structures that every module fills and reads. The notation is language neutral (the implementation language is chosen later). Every structure here has a matching JSON form, described in `03_intermediate_formats.md`. Each module has one **reader** (JSON file into these structures) and one **writer** (these structures into a JSON file).

---

## 1. Token and token list (lexer output)

```
enum TokenKind {
  INT16, INT32, UINT16, UINT32, FLOAT, CHAR,
  KHALI, DHANCHA, KAAM, WAPIS, AGAR, WARNA, JABTAK, NIKAL,
  MEINDALO, LIKHO, AUR, YA, NAHI, BAHAR,
  CLASS, DO,
  ID, NUM, FNUM, CHR,
  PLUS, MINUS, STAR, SLASH, PERCENT, LT, GT, EQ, LE, GE, NE,
  LPAREN, RPAREN, LBRACE, RBRACE, LBRACKET, RBRACKET, SEMI, COMMA, DOT,
  EOF
}                                   // 47 kinds

struct Token {
  kind    : TokenKind
  lexeme  : string                  // exact text from the source
  line    : int                     // starts at 1
  col     : int                     // starts at 1
  value   : int | float | char | none   // only for NUM, FNUM, CHR
}

TokenList = array of Token          // ends with one EOF token
```

Why an array: the parser moves forward with one token of lookahead, so an array and an index (the cursor) is the simplest fit.

---

## 2. Types

```
enum Base { INT16, INT32, UINT16, UINT32, FLOAT, CHAR, STRUCT }

struct TypeDesc {
  base       : Base
  structName : string | none        // only when base is STRUCT
}

struct StructInfo {                 // layout, filled by semantic analysis
  name   : string
  fields : array of Field
  size   : int
  align  : int
}
struct Field {
  name   : string
  type   : TypeDesc
  count  : int | none               // array length, none if not an array
  offset : int                      // byte offset inside the struct
}
```

Sizes and alignment: int16 and uint16 are 2, int32, uint32 and float are 4, char is 1. A field sits at the next offset that is a multiple of its alignment. The struct size is rounded up to its largest alignment.

---

## 3. Symbol table (flat table, option C)

```
struct Scope {
  id     : int
  parent : int | none               // none only for the global scope
  kind   : global | function | block
  owner  : string | none            // function name, or "if@LINE" and "while@LINE" for blocks
}

struct Symbol {
  id       : int
  name     : string
  kind     : var | func
  type     : TypeDesc               // variable type, or none for func
  count    : int | none             // array length for arrays
  ret      : Base | KHALI           // functions only
  params   : array of TypeDesc      // functions only
  defined  : bool                   // functions only, false for a bare prototype
  scope    : int                    // scope id where it is declared
  linkage  : local | export | import
  line     : int
}

struct SymbolTable {
  scopes  : array of Scope          // index = scope id
  symbols : array of Symbol         // index = symbol id
  structs : array of StructInfo
  index   : hash map from (scopeId, name) to symbolId   // in memory only
}
```

Operations:

| Operation | What it does |
|---|---|
| `openScope(kind, owner)` | adds a Scope whose parent is the current scope and makes it current |
| `closeScope()` | makes the parent the current scope (the scope itself stays in the table) |
| `declare(name, ...)` | fails with SEM002 if `(current, name)` already exists, else adds a Symbol |
| `lookup(name)` | tries `(current, name)`, then the parent scope, and so on up to the global scope |
| `lookupLocal(name)` | tries only the current scope |

Nothing is ever deleted, so the finished table can be written to a file and read back whole. Symbols are referred to by id everywhere else (AST, quadruples, assembly).

---

## 4. AST (parser output)

Every node has a `line`. Child positions are named, not numbered.

| Node | Fields |
|---|---|
| `Program` | globals (list), functions (list) |
| `GlobalVar` | name, type, array |
| `ExternVar` | name, type, array |
| `StructDef` | name, fields (list of `VarDecl`) |
| `Function` | name, ret, params (list of `Param`), body (`Block` or none for a prototype) |
| `Param` | name, type |
| `Block` | decls (list of `VarDecl`), stmts (list) |
| `VarDecl` | name, type, array |
| `Assign` | target (`Ref`), value (expr) |
| `CallStmt` | name, args |
| `If` | cond, then (`Block`), else (`Block`, `If`, or none) |
| `While` | cond, body (`Block`) |
| `Break` | none |
| `Return` | value (expr or none) |
| `Print` | value (expr) |
| `Logical` | op (`aur` or `ya`), left, right |
| `Not` | operand |
| `Cmp` | op (`<` `>` `=` `<=` `>=` `!=`), left, right |
| `BinOp` | op (`+` `-` `*` `/` `%`), left, right |
| `Neg` | operand |
| `Call` | name, args |
| `Ref` | name, index (expr or none), member (`Ref` tail or none) |
| `IntLit` | value |
| `FloatLit` | value |
| `CharLit` | value |

`Ref` models `roster[i].marks[j]` as a chain: name `roster` with index `i`, whose member is name `marks` with index `j`, whose member is none.

## 5. Annotated AST (semantic output)

Same tree, plus:

| Added to | Field | Meaning |
|---|---|---|
| every expression node | `type` | the type of the value (for example `int32`) |
| `Ref`, `Call`, `CallStmt`, `VarDecl`, `Param`, `Function` | `sym` | symbol id from the symbol table |
| `Block` | `scope` | scope id of this block |
| new node `Convert` | `from`, `to`, `operand` | an explicit conversion inserted wherever the rules in the language spec section 5.3 convert a value |

The symbol table is written to its own file next to the annotated AST.

---

## 6. Quadruples (codegen 1 and optimizer 1)

```
struct Quad {
  op     : string                   // see table below
  type   : string | none            // type the operation works on
  arg1   : string | none
  arg2   : string | none
  result : string | none
  from   : string | none            // only for cvt (source type)
}

struct FunctionCode {
  name, sym, ret, params, locals, code : array of Quad
}

struct TacProgram {
  structs, globals, prototypes, functions : array of FunctionCode
}
```

Operand text forms: a variable is `name#symbolId` (for example `x#2`), a temporary is `t` plus a number (`t1`), a constant is its literal text (`5`, `3.5`, `'A'`), a label is `L` plus a number.

| Op | Meaning |
|---|---|
| `add sub mul div mod` | `result = arg1 op arg2` |
| `neg` | `result = - arg1` |
| `assign` | `result = arg1` |
| `cvt` | `result = (type) arg1`, with `from` giving the old type |
| `aref` | `result = arg1[arg2]` where `arg2` is a byte offset (Dragon 6.2.2) |
| `aset` | `result[arg1] = arg2` where `arg1` is a byte offset |
| `label` | defines label `result` |
| `jump` | goto `result` |
| `ifeq ifne iflt ifgt ifle ifge` | if `arg1` relation `arg2` then goto `result` |
| `param` | push argument `arg1` |
| `call` | `result = call arg1` with `arg2` arguments (`result` may be none) |
| `ret` | return `arg1` (none for `khali`) |
| `print` | print `arg1` (lowered to a runtime call in codegen 2) |

There is no `and` or `or` quad. `aur`, `ya` and `nahi` compile into conditional jumps, which gives short circuit evaluation for free (Dragon 6.6).

---

## 7. Assembly (codegen 2 and optimizer 2)

```
struct AsmProgram {
  target : { isa, syntax, os }
  data   : array of DataItem        // label, size, count, init, linkage
  text   : array of AsmItem         // a label line or an instruction
}
struct AsmItem {
  label   : string | none           // a label definition, or
  linkage : local | export | import | none
  op      : string | none           // an instruction
  args    : array of string
  comment : string | none
}
```

The exact instruction set depends on the target chosen in the next phase (see the open items in `00_decision_log.md`).

## 8. Object file (assembler output) and link map

```
struct ObjectFile {
  target      : { isa, os }
  sections    : array of { name, size, hex }     // hex = bytes as text
  symbols     : array of { name, section, offset, binding, sig }
  relocations : array of { section, offset, symbol, type, addend }
}
```

`binding` is `global`, `local` or `undefined` (imported). `sig` is a text signature such as `int32(int32,int32)` for functions or `int32[10]` for data, so the linker can detect mismatches (LNK004).

---

## 9. Diagnostics (every module)

```
struct Diagnostic {
  severity : error | warning
  code     : string                 // LEX001, PAR002, SEM003, LNK001, ...
  message  : string
  file     : string
  line     : int
  col      : int
}
```

A module that finds any `error` writes its output file with `status: "error"` and the list of diagnostics, and exits with a non zero code. The next module will not accept a file whose status is not `ok`.

---

## 10. Reader and writer contract

Each module `M` that produces structure `S` has `write_S(path, S)`. Each module that consumes `S` has `read_S(path) -> S or error`. A reader checks three things before trusting a file: the `format` id, the `version` number, and `status == "ok"`. Shared reader and writer code lives in `src/common/`.
