# citu language specification (v1.0 draft)

citu is a small statically typed language with Urdu flavoured keywords, compiled by icc (ITU compiler collection). This document defines its lexical rules (tokens), its syntax (grammar), what is not allowed, and its meaning (semantic rules). Design reasons for each choice are in `00_decision_log.md`.

Example programs that use every feature are in example_source_programs. 

---

## 1. Lexical specification

### 1.1 Token kinds (47 in total)

| Group | Kind and lexeme | Count |
|---|---|---|
| Type keywords | `INT16` int16, `INT32` int32, `UINT16` uint16, `UINT32` uint32, `FLOAT` float, `CHAR` char | 6 |
| Other keywords | `KHALI` khali (void), `DHANCHA` dhancha (struct), `KAAM` kaam (function), `WAPIS` wapis (return), `AGAR` agar (if), `WARNA` warna (else), `JABTAK` jabtak (while), `NIKAL` nikal (break), `MEINDALO` meindalo (assign), `LIKHO` likho (print), `AUR` aur (and), `YA` ya (or), `NAHI` nahi (not), `BAHAR` bahar (extern) | 14 |
| Rejected words | `CLASS` class, `DO` do | 2 |
| Names and literals | `ID`, `NUM`, `FNUM`, `CHR` | 4 |
| Operators | `PLUS` +, `MINUS` -, `STAR` *, `SLASH` /, `PERCENT` %, `LT` <, `GT` >, `EQ` =, `LE` <=, `GE` >=, `NE` != | 11 |
| Delimiters | `LPAREN` (, `RPAREN` ), `LBRACE` {, `RBRACE` }, `LBRACKET` [, `RBRACKET` ], `SEMI` ;, `COMMA` ,, `DOT` . | 9 |
| End marker | `EOF` | 1 |

Note: `=` means "equal to" in conditions. Assignment is the word `meindalo`, so `=` never means assignment.

### 1.2 Lexical rules (patterns)

| Token | Pattern |
|---|---|
| `ID` | letter or `_`, then any letters, digits or `_`; at most 63 characters |
| `NUM` | one or more decimal digits |
| `FNUM` | digits, a dot, digits (for example `3.5`; `3.` and `.5` are not valid) |
| `CHR` | a single character in single quotes; escapes `\n \t \0 \\ \'` |
| Keywords | exact spelling, lowercase; a keyword always wins over `ID` |
| Skipped | spaces, tabs, newlines, `// ...` to end of line, `/* ... */` (not nested) |

Rules: the lexer always takes the longest match (so `<=` is one token, not two). Every token records its line and column (starting at 1). `NUM` and `FNUM` and `CHR` also record their value.

### 1.3 Lexical errors

| Code | Meaning |
|---|---|
| LEX001 | illegal character |
| LEX002 | unterminated `/* */` comment |
| LEX003 | malformed character literal |
| LEX004 | number does not fit in 32 bits |
| LEX005 | unsupported word (`class`, `do`) |
| LEX006 | identifier longer than 63 characters |

---

## 2. Syntax (grammar)

Written to be LL(1) friendly (left factored, no left recursion), following Dragon 4.3 and 4.4. `eps` is the empty string.

```
Program     -> GlobalSect FuncList
GlobalSect  -> GlobalItem GlobalSect | eps
GlobalItem  -> bahar PrimType id DeclTail
             | dhancha id GItemTail
             | PrimType id DeclTail
GItemTail   -> { Decl DeclList } | id DeclTail

FuncList    -> Func FuncList | eps
Func        -> kaam RetType id ( ParamList ) FuncTail
FuncTail    -> Block | ;
RetType     -> PrimType | khali
ParamList   -> Param ParamTail | eps
ParamTail   -> , Param ParamTail | eps
Param       -> PrimType id

Block       -> { DeclList StmtList }
DeclList    -> Decl DeclList | eps
Decl        -> Type id DeclTail
DeclTail    -> [ num ] ; | ;
Type        -> PrimType | dhancha id
PrimType    -> int16 | int32 | uint16 | uint32 | float | char

StmtList    -> Stmt StmtList | eps
Stmt        -> id StmtTail | If | While | Break | Return | Print
StmtTail    -> ( ArgList ) ; | Idx Member meindalo Expr ;
If          -> agar ( Cond ) Block ElsePart
ElsePart    -> warna ElseTail | eps
ElseTail    -> Block | If
While       -> jabtak ( Cond ) Block
Break       -> nikal ;
Return      -> wapis RetVal ;
RetVal      -> Expr | eps
Print       -> likho ( Expr ) ;

Cond        -> AndCond OrTail
OrTail      -> ya AndCond OrTail | eps
AndCond     -> NotCond AndTail
AndTail     -> aur NotCond AndTail | eps
NotCond     -> nahi NotCond | Expr Rel Expr
Rel         -> < | > | = | <= | >= | !=

Expr        -> Term ExprT
ExprT       -> + Term ExprT | - Term ExprT | eps
Term        -> Factor TermT
TermT       -> * Factor TermT | / Factor TermT | % Factor TermT | eps
Factor      -> id FactorTail | num | fnum | chr | ( Expr ) | - Factor
FactorTail  -> ( ArgList ) | Idx Member
Idx         -> [ Expr ] | eps
Member      -> . id Idx Member | eps
ArgList     -> Expr ArgTail | eps
ArgTail     -> , Expr ArgTail | eps
```

### 2.1 Operator precedence (highest first)

| Level | Operators | Notes |
|---|---|---|
| 1 | unary `-` | right to left |
| 2 | `*` `/` `%` | left to right |
| 3 | `+` `-` | left to right |
| 4 | `<` `>` `=` `<=` `>=` `!=` | one comparison per condition, no chaining |
| 5 | `nahi` | |
| 6 | `aur` | short circuit |
| 7 | `ya` | short circuit |

### 2.2 LL(1) trouble spots and how the grammar handles them

| Spot | Handling |
|---|---|
| Statement starting with `id` (call or assignment) | `StmtTail` decides by the next token: `(` is a call, `[`, `.` or `meindalo` is an assignment |
| Expression starting with `id` (variable or call) | `FactorTail` decides by `(` versus anything else |
| Dangling else | cannot happen: `warna` can only follow a closed `Block`, and `warna` is never in FOLLOW of a statement |
| `( Expr )` versus `( Cond )` | conditions cannot contain grouping parentheses, so only `( Expr )` exists |
| Global item starts | `bahar`, `dhancha`, or a primitive type, all different; after `dhancha id` the next token is `{` (struct definition) or `id` (variable) |
| Unary minus versus binary minus | binary minus is only read in `ExprT`, unary only at the start of a `Factor` |

Full FIRST and FOLLOW tables will be generated and checked in the parser phase (Dragon 4.4.2).

### 2.3 Syntax errors

| Code | Meaning |
|---|---|
| PAR001 | unexpected token (expected X, found Y) |
| PAR002 | block required: `agar`, `warna` and `jabtak` bodies must be inside `{ }` |
| PAR003 | declaration after a statement (declarations must come first in a block) |
| PAR004 | unexpected end of file |

---

## 3. Features that are not allowed

| Feature | How the compiler rejects it |
|---|---|
| Classes | `class` is a reserved word, the lexer reports LEX005 "classes are not supported in citu" |
| `do while` | `do` is a reserved word, the lexer reports LEX005 "do while is not supported in citu" |
| Statements without braces | the grammar only accepts a `Block` after `agar`, `warna` and `jabtak`, so a one line body is PAR002 |
| Declarations in the middle of code | a `Block` is declarations first, then statements, so a late declaration is PAR003 |
| Struct passed, returned or assigned whole | semantic error SEM011 |
| Grouping parentheses in conditions | syntax error |
| Casts, pointers, goto, switch, for | not in the grammar |

## 4. Required features (all present)

Functions (with parameters, return values, recursion, prototypes), `jabtak` loops, `agar` and `warna` (including `warna agar`), `dhancha` structs (nested, in arrays, with array fields), braces in every scope, arrays, `nikal`, logical operators, linking across files (`bahar`, prototypes).

---

## 5. Semantic rules

### 5.1 Types and sizes

| Type | Size (bytes) | Alignment | Meaning |
|---|---|---|---|
| `int16` | 2 | 2 | signed integer |
| `int32` | 4 | 4 | signed integer |
| `uint16` | 2 | 2 | unsigned integer |
| `uint32` | 4 | 4 | unsigned integer |
| `float` | 4 | 4 | IEEE 754 single |
| `char` | 1 | 1 | unsigned 8 bit, prints as a character |
| `dhancha S` | fields in order, each at its own alignment, total rounded up to the largest alignment | | |
| array of T, n items | n times size of T | alignment of T | one dimension only |

### 5.2 Scope and names
1. Every `{ }` opens a new scope. A function's parameters and its body block share one scope.
2. A name must be declared before use. The same name cannot be declared twice in one scope (SEM002). An inner scope may hide an outer name.
3. Globals and functions share one global name space. Struct names are separate from variable names.
4. Structs are defined at global level only, before their first use. A struct cannot contain itself.

### 5.3 Expressions and conversions
1. Integer literal type: `int32` if it fits, else `uint32`, else error.
2. Operands narrower than 32 bits are promoted to `int32` before arithmetic. The result is `float` if either side is float, else `uint32` if either side is `uint32`, else `int32`.
3. Assignment: integer to integer truncates (warning when data can be lost), integer to float is allowed, float to integer is an error (SEM003).
4. Conditions compare numbers. `%` works on integers only.
5. A constant divisor of zero is an error (SEM012). A constant array index out of range is an error (SEM013).
6. The semantic phase makes every implicit conversion explicit in the annotated AST.

### 5.4 Functions
1. Each function name is defined once. A prototype and its definition must agree on return type, parameter count and parameter types (SEM006).
2. Calls must match the arguments in count and type (SEM006). A `khali` function cannot be used inside an expression (SEM010).
3. A non-`khali` function must end with a top-level `wapis expr;`. A `khali` function may use `wapis;` and must not return a value (SEM005).
4. Parameters are passed by value. Arrays and structs cannot be parameters.
5. `main` (returning `int32`, no parameters) is required at link time only. A file without `main` can still be compiled on its own.

### 5.5 Statements
1. `nikal` is only legal inside `jabtak` (SEM004).
2. `likho(e)` accepts any integer, float or char value. Integers print as numbers, floats as decimals, chars as characters.
3. Globals start at zero. Locals are undefined until assigned.

### 5.6 Semantic error codes

| Code | Meaning |
|---|---|
| SEM001 | undeclared name |
| SEM002 | name already declared in this scope |
| SEM003 | type mismatch |
| SEM004 | `nikal` outside a loop |
| SEM005 | missing or wrong `wapis` |
| SEM006 | call or prototype mismatch |
| SEM007 | no such struct field |
| SEM008 | indexing a non array, or using `.` on a non struct |
| SEM009 | unknown or duplicate struct |
| SEM010 | `khali` value used in an expression |
| SEM011 | struct used as a value (parameter, return, whole assignment) |
| SEM012 | constant division by zero |
| SEM013 | constant index out of range |

---

## 6. Linking model

- Every global variable and function defined in a file is exported.
- `bahar T name;` imports a global of primitive type or array. A function prototype imports a function.
- Importing something nobody defines is LNK001. Two files defining the same name is LNK002. No `main` in the final program is LNK003. A mismatch between an import and its definition (type or signature) is LNK004.
- The runtime support for `likho` lives in `lib/` and is linked in automatically.

## 7. Expected output of the example programs

| Program | Output, in order |
|---|---|
| `01_basics.citu` | 285, 5, 5, 7, 4, 5, 8, -6, 4000000000, 7.25, B |
| `02_structs.citu` | 40, 255, 103 |
| `03_main.citu` + `03_lib.citu` | 120, 6, 10, -1, 0, 1, 11, 5 |

These are checked by hand. They become golden tests in `tests/`.