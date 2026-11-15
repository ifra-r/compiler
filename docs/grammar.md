Draft grammar (v0.1)

Lexical rules 

Class	                    Rule
Keywords	                int16 int32 uint16 uint32 float char khali dhancha kaam wapis agar warna jabtak nikal meindalo likho
Reserved and rejected	    class, do (the lexer recognises them so it can give a proper “not supported in citu” error)
id	                        letter or _, then letters, digits or _
num	                        digit+
fnum	                    digit+ . digit+
chr	                        'x' with escapes \n \t \0 \\ \'
Operators	                + - * / % < > = <= >= !=
Delimiters	                ( ) { } [ ] ; , .
Skipped	                    whitespace, // ... to end of line, /* ... */ (not nested)


Syntax rules (written to be LL(1) friendly, left-factored):

Program     -> GlobalSect FuncList
GlobalSect  -> GlobalItem GlobalSect | eps
GlobalItem  -> dhancha id GItemTail | PrimType id DeclTail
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
ElsePart    -> warna Block | eps
While       -> jabtak ( Cond ) Block
Break       -> nikal ;
Return      -> wapis RetVal ;
RetVal      -> Expr | eps
Print       -> likho ( Expr ) ;
Cond        -> Expr Rel Expr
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