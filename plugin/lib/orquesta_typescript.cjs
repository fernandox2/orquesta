"use strict";

const fs = require("node:fs");
const crypto = require("node:crypto");
const path = require("node:path");

function analyze(input) {
  const root = fs.realpathSync(process.cwd());
  const target = path.resolve(root, input.file);
  let library;
  for (let dir = path.dirname(target); ; dir = path.dirname(dir)) {
    const candidate = path.join(dir, "node_modules", "typescript");
    if (fs.existsSync(path.join(candidate, "package.json"))) {
      library = candidate;
      break;
    }
    if (dir === root) break;
  }
  if (!library) throw Error("TypeScript is unavailable. Use the project's installed typescript package.");
  const ts = require(library);
  const files = input.files.map(p => path.resolve(root, p));
  const key = p => {
    const value = path.resolve(p).split(path.sep).join("/");
    return ts.sys.useCaseSensitiveFileNames ? value : value.toLowerCase();
  };
  const editable = new Set(files.map(key));
  const warnings = [];
  let incomplete = false;
  let options = { allowJs: true, allowImportingTsExtensions: true, noEmit: true,
    module: ts.ModuleKind.NodeNext, moduleResolution: ts.ModuleResolutionKind.NodeNext };
  let roots = files;
  const configuration = new Map();
  const manifests = new Map();
  const configTexts = new Map();
  let projectConfig;
  function observe(p) {
    if (!p.toLowerCase().endsWith(".json") || configuration.has(p)) return;
    try {
      const data = fs.readFileSync(p);
      configuration.set(p, crypto.createHash("sha256").update(data).digest("hex"));
      if (path.basename(p) === "package.json") manifests.set(p, data.toString("utf8").replace(/^\uFEFF/, ""));
      if (path.basename(p).toLowerCase() === "tsconfig.json") {
        const bom = data.subarray(0, 2).toString("hex");
        const charset = bom === "fffe" ? "utf-16le" : bom === "feff" ? "utf-16be" : "utf-8";
        configTexts.set(p, new TextDecoder(charset, {fatal: true}).decode(data));
      }
    } catch (error) {
      if (!["ENOENT", "ENOTDIR"].includes(error.code)) throw error;
      configuration.set(p, null);
    }
  }
  const fileExists = p => { observe(p); return ts.sys.fileExists(p); };
  const readFile = p => { observe(p); return configTexts.get(p) ?? ts.sys.readFile(p); };
  const config = ts.findConfigFile(path.dirname(target), p =>
    (key(p) === key(root) || key(p).startsWith(key(root) + "/")) && fileExists(p));
  if (config) {
    const loaded = ts.readConfigFile(config, readFile);
    if (loaded.error) throw Error("Cannot read " + path.relative(root, config));
    // Capture the JSONC parser's result before the compiler expands defaults.
    // Its input is the exact byte sequence already hashed in configuration.
    const rootKeys = new Set(["compilerOptions", "files", "include", "exclude", "$schema"]);
    projectConfig = {
      supported: Object.keys(loaded.config).every(k => rootKeys.has(k)),
      words: new Set(JSON.stringify(loaded.config).split(/[^A-Za-z0-9_$]+/)),
    };
    const parsed = ts.parseJsonConfigFileContent(loaded.config, { ...ts.sys, readFile, fileExists }, path.dirname(config), {}, config);
    if (parsed.errors.length) throw Error(ts.flattenDiagnosticMessageText(parsed.errors[0].messageText, " "));
    roots = parsed.fileNames;
    options = parsed.options;
    if (!roots.some(p => key(p) === key(target))) throw Error("The selected file is outside its TypeScript configuration.");
    // The Language Service covers one compiler project. Unloaded consumers may use an exported symbol.
    const configured = new Set(roots.map(key));
    if (parsed.projectReferences?.length || files.some(p => !configured.has(key(p)))) {
      incomplete = true;
      warnings.push("Other source files or referenced projects are outside this TypeScript configuration.");
    }
  }
  const proposed = new Map();
  const host = {
    ...ts.sys, readFile, fileExists,
    useCaseSensitiveFileNames: () => ts.sys.useCaseSensitiveFileNames,
    getCompilationSettings: () => options,
    getScriptFileNames: () => roots,
    getScriptVersion: p => proposed.has(key(p)) ? "1" : "0",
    getScriptSnapshot: p => {
      const text = proposed.get(key(p)) ?? readFile(p);
      return text === undefined ? undefined : ts.ScriptSnapshot.fromString(text);
    },
    getCurrentDirectory: () => root,
    getDefaultLibFileName: opts => ts.getDefaultLibFilePath(opts),
  };
  const service = ts.createLanguageService(host);
  let emitService;
  try {
    const program = service.getProgram();
    const source = program.getSourceFile(target);
    if (!source) throw Error("The TypeScript language service could not open this file.");
    const starts = source.getLineStarts();
    const beginning = starts[input.line - 1];
    if (beginning === undefined) throw Error("Position is outside the file.");
    const line = source.text.slice(beginning, starts[input.line]).replace(/[\r\n\u2028\u2029]+$/u, "");
    const characters = [...line];
    if (input.column > characters.length) throw Error("Position is outside the file.");
    const offset = beginning + characters.slice(0, input.column - 1).join("").length;
    const info = service.getRenameInfo(target, offset);
    if (!info.canRename || info.fileToRename) throw Error(info.localizedErrorMessage || "This is not a renameable symbol.");
    const span = info.triggerSpan;
    if (offset < span.start || offset >= span.start + span.length) throw Error("Place the cursor inside the identifier.");
    const name = source.text.slice(span.start, span.start + span.length);
    if (!ts.isIdentifierText(name, ts.ScriptTarget.Latest)) throw Error("Only named identifiers are supported.");
    if (input.to) {
      const token = ts.stringToToken(input.to);
      if (!ts.isIdentifierText(input.to, ts.ScriptTarget.Latest) ||
          (token >= ts.SyntaxKind.FirstKeyword && token <= ts.SyntaxKind.LastKeyword)) {
        throw Error("Choose a valid TypeScript identifier.");
      }
    }
    const locations = service.findRenameLocations(target, offset, false, false, true) || [];
    const definitions = service.getDefinitionAtPosition(target, offset) || [];
    const references = [];
    const editSnapshots = new Map();
    if (input.to && [...definitions, ...locations].some(loc => program.getSourceFile(loc.fileName)?.isDeclarationFile)) {
      incomplete = true;
      warnings.push("A TypeScript declaration file may describe a separate runtime export; update both contracts manually.");
    }
    const editStarts = new Map();
    function describe(file, start, extra = {}) {
      const { line: row } = file.getLineAndCharacterOfPosition(start);
      const column = [...file.text.slice(file.getPositionOfLineAndCharacter(row, 0), start)].length + 1;
      return {path: path.relative(root, file.fileName).split(path.sep).join("/"), line: row + 1, column,
        kind: definitions.some(d => d.fileName === file.fileName && d.textSpan.start === start) ? "definition" : "reference",
        ...extra};
    }
    const spanKey = (file, pos) => key(file) + ":" + pos;
    for (const loc of locations) {
      if (!editable.has(key(loc.fileName))) {
        incomplete = true;
        warnings.push("The symbol has a reference outside editable project files.");
        continue;
      }
      const file = program.getSourceFile(loc.fileName);
      const start = loc.textSpan.start;
      if (!file || file.text.slice(start, start + loc.textSpan.length) !== name) {
        throw Error("The language service returned a reference that could not be validated.");
      }
      const ref = describe(file, start, {prefix: loc.prefixText || "", suffix: loc.suffixText || ""});
      if (input.to) {
        ref.start_utf16 = start;
        ref.length_utf16 = loc.textSpan.length;
        if (!editSnapshots.has(ref.path)) {
          editSnapshots.set(ref.path, crypto.createHash("sha256").update(file.text, "utf16le").digest("hex"));
        }
      }
      editStarts.set(spanKey(file.fileName, start), ref);
      references.push(ref);
    }
    if (input.impact) {
      const seen = new Set(editStarts.keys());
      for (const ref of references) ref.rename_edit = true;
      for (const group of service.findReferences(target, offset) || []) {
        for (const ref of group.references) {
          const id = spanKey(ref.fileName, ref.textSpan.start);
          if (seen.has(id) || !editable.has(key(ref.fileName))) continue;
          const file = program.getSourceFile(ref.fileName);
          if (!file) continue;
          const start = ref.textSpan.start;
          const spelling = file.text.slice(start, start + ref.textSpan.length);
          references.push(describe(file, start, {spelling, rename_edit: false}));
          seen.add(id);
        }
      }
    }
    const checker = program.getTypeChecker();
    // Prove the declaration form, not just the Language Service's display kind.
    // Only module-level ordinary functions and primitive constants have a
    // supported automatic edit. Named imports/reexports stay compiler-bound.
    let lexicalKind, selectedFunction, selectedConstant;
    if (input.to && definitions.length === 1) {
      const definition = definitions[0];
      const file = program.getSourceFile(definition.fileName);
      const selectedName = node => node.name && ts.isIdentifier(node.name) && node.name.getStart(file) === definition.textSpan.start;
      if (file && !file.isDeclarationFile && ts.isExternalModule(file)) {
        for (const statement of file.statements) {
          if (statement.decorators?.length || statement.modifiers?.some(m =>
              m.kind === ts.SyntaxKind.DefaultKeyword || m.kind === ts.SyntaxKind.Decorator)) continue;
          if (ts.isFunctionDeclaration(statement) && statement.body && selectedName(statement)) selectedFunction = statement;
          if (!ts.isVariableStatement(statement) || !(statement.declarationList.flags & ts.NodeFlags.Const)) continue;
          for (const decl of statement.declarationList.declarations) {
            if (!selectedName(decl) || !decl.initializer) continue;
            if (ts.isArrowFunction(decl.initializer) || ts.isFunctionExpression(decl.initializer)) selectedFunction = decl.initializer;
            if (ts.isStringLiteralLike(decl.initializer) || ts.isNumericLiteral(decl.initializer) ||
                [ts.SyntaxKind.BigIntLiteral, ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword,
                 ts.SyntaxKind.NullKeyword].includes(decl.initializer.kind)) {
              lexicalKind = "constant";
              selectedConstant = decl.initializer;
            }
          }
        }
      }
    }
    if (selectedFunction) lexicalKind = "function";
    const applyWarnings = new Set();
    const extensions = [[".ts", ".tsx", ".js", ".jsx"], [".mts", ".mjs"], [".cts", ".cjs"]];
    function runtimeFile(p) {
      try {
        return fs.statSync(p).isFile();
      } catch (error) {
        if (!["ENOENT", "ENOTDIR"].includes(error.code)) throw error;
        // Also watch ignored build outputs: one can appear while the edit is being published.
        configuration.set(p, null);
        return false;
      }
    }
    if (input.to) {
      if (projectConfig && !projectConfig.supported) {
        applyWarnings.add("Unverified runtime configuration in " + path.relative(root, config));
      }
      if (projectConfig && [name, input.to].some(spelling => projectConfig.words.has(spelling))) {
        applyWarnings.add("A symbol name is present in TypeScript runtime configuration " + path.relative(root, config));
      }
      if (["paths", "baseUrl", "rootDirs", "moduleSuffixes", "customConditions", "plugins"].some(k => options[k] !== undefined)) {
        applyWarnings.add("Custom TypeScript module resolution needs manual review.");
      }
      // Node and TypeScript can select different conditions. Stamp each source's package scope,
      // including currently absent manifests or nested compiler configurations.
      const visited = new Set();
      for (const file of files) {
        for (let dir = path.dirname(file); !visited.has(dir); dir = path.dirname(dir)) {
          visited.add(dir);
          const pkg = path.join(dir, "package.json");
          observe(pkg);
          if (manifests.has(pkg)) {
            try {
              const manifest = JSON.parse(manifests.get(pkg));
              if (["imports", "exports", "typesVersions"].some(field => Object.hasOwn(manifest, field))) {
                applyWarnings.add("Custom package module resolution in " + path.relative(root, pkg) + " needs manual review.");
              }
            } catch {
              applyWarnings.add("Cannot verify package module resolution in " + path.relative(root, pkg));
            }
          }
          for (const name of ["tsconfig.json", "jsconfig.json"]) {
            const candidate = path.join(dir, name);
            if (fileExists(candidate) && (!config || key(candidate) !== key(config))) {
              applyWarnings.add("Multiple project configurations may change module resolution in " + path.relative(root, dir));
            }
          }
          if (dir === root) break;
        }
      }
      for (const file of new Set(locations.map(loc => path.resolve(loc.fileName)))) {
        const ext = path.extname(file).toLowerCase();
        const family = extensions.find(group => group.includes(ext)) || [];
        for (const peer of family) {
          if (peer === ext) continue;
          const candidate = file.slice(0, -ext.length) + peer;
          if (runtimeFile(candidate)) {
            applyWarnings.add("TypeScript and runtime resolution may select different sibling files: " + path.relative(root, candidate));
          }
        }
      }
    }
    const dynamicNames = new Set(["eval", "Function", "Reflect", "Proxy", "require", "globalThis", "global", "window", "constructor"]);
    const codeModules = new Set(["vm", "node:vm", "module", "node:module", "worker_threads", "node:worker_threads"]);
    // Calls, getters, coercions and default parameters can observe their caller's
    // name through a native stack, even in code with no literal "stack" or "Error".
    // Keep automatic function renames to primitive returns and number arithmetic.
    const syntax = ts.SyntaxKind;
    const emitTarget = ts.getEmitScriptTarget(options);
    const dependent = Symbol("argument needed");
    const arithmetic = new Map([
      [syntax.PlusToken, (a, b) => a + b], [syntax.MinusToken, (a, b) => a - b],
      [syntax.AsteriskToken, (a, b) => a * b], [syntax.SlashToken, (a, b) => a / b],
      [syntax.PercentToken, (a, b) => a % b], [syntax.AsteriskAsteriskToken, (a, b) => a ** b],
      [syntax.AmpersandToken, (a, b) => a & b], [syntax.BarToken, (a, b) => a | b], [syntax.CaretToken, (a, b) => a ^ b],
      [syntax.LessThanLessThanToken, (a, b) => a << b], [syntax.GreaterThanGreaterThanToken, (a, b) => a >> b],
      [syntax.GreaterThanGreaterThanGreaterThanToken, (a, b) => a >>> b],
    ]);
    // All operands are primitives produced here. Bound the work before shifts or
    // exponentiation allocate results; overflow of this analysis stays in preview.
    const maxBits = 4096;
    let remainingNumericNodes = 100_000;
    function numericValue(node, lookup, call) {
      if (--remainingNumericNodes < 0) return undefined;
      if (ts.isNumericLiteral(node)) return Number(node.text);
      if (ts.isBigIntLiteral(node)) {
        if (emitTarget < ts.ScriptTarget.ES2020 || node.text.length > maxBits) return undefined;
        const spelling = node.text.slice(0, -1).replace(/_/g, "");
        if (!/^(?:[0-9]+|0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+)$/.test(spelling)) return undefined;
        const value = BigInt(spelling);
        return value.toString(2).length <= maxBits ? value : undefined;
      }
      if (ts.isIdentifier(node)) return lookup(node);
      if (ts.isCallExpression(node)) return call?.(node);
      if (ts.isParenthesizedExpression(node)) return numericValue(node.expression, lookup, call);
      if (ts.isPrefixUnaryExpression(node)) {
        if (![syntax.PlusToken, syntax.MinusToken, syntax.TildeToken].includes(node.operator)) return undefined;
        const value = numericValue(node.operand, lookup, call);
        if (value === undefined || value === dependent) return value;
        if (node.operator === syntax.PlusToken) return typeof value === "number" ? value : undefined;
        return node.operator === syntax.MinusToken ? -value : ~value;
      }
      if (!ts.isBinaryExpression(node)) return undefined;
      const op = node.operatorToken.kind, compute = arithmetic.get(op);
      // Older targets lower ** to a call to the replaceable Math.pow.
      if (!compute || op === syntax.AsteriskAsteriskToken && emitTarget < ts.ScriptTarget.ES2016) return undefined;
      const a = numericValue(node.left, lookup, call), b = numericValue(node.right, lookup, call);
      if (a === undefined || b === undefined) return undefined;
      if (a === dependent || b === dependent) return dependent;
      if (typeof a !== typeof b) return undefined;
      if (typeof a === "bigint") {
        if (op === syntax.GreaterThanGreaterThanGreaterThanToken ||
            (op === syntax.SlashToken || op === syntax.PercentToken) && b === 0n) return undefined;
        if (op === syntax.AsteriskAsteriskToken && (b < 0n || b > BigInt(maxBits) ||
            BigInt(a.toString(2).length) * b > BigInt(maxBits))) return undefined;
        if ((op === syntax.LessThanLessThanToken || op === syntax.GreaterThanGreaterThanToken) &&
            (b > BigInt(maxBits) || b < -BigInt(maxBits))) return undefined;
      }
      const result = compute(a, b);
      return typeof result === "bigint" && result.toString(2).length > maxBits ? undefined : result;
    }
    function numericBody(fn, values) {
      if (fn.asteriskToken || fn.modifiers?.some(m => m.kind === syntax.AsyncKeyword) ||
          fn.parameters.some(p => !ts.isIdentifier(p.name) || p.name.text === "this" ||
            p.initializer || p.dotDotDotToken || p.modifiers?.length)) return null;
      const required = new Set(), locals = new Map(), parameters = new Map();
      for (const [index, param] of fn.parameters.entries()) {
        const binding = checker.getSymbolAtLocation(param.name);
        if (!binding) return null;
        parameters.set(binding, index);
      }
      function numeric(expr) {
        return numericValue(expr, id => {
          const symbol = checker.getSymbolAtLocation(id);
          if (!parameters.has(symbol)) return locals.get(symbol);
          const index = parameters.get(symbol);
          required.add(index);
          return values ? values.get(index) : dependent;
        });
      }
      let returned = fn.body;
      if (ts.isBlock(returned)) {
        const statements = returned.statements;
        if (!statements.length) return { required };
        const last = statements[statements.length - 1];
        if (!ts.isReturnStatement(last)) return null;
        for (const statement of statements.slice(0, -1)) {
          if (!ts.isVariableStatement(statement) || !(statement.declarationList.flags & ts.NodeFlags.Const)) return null;
          for (const decl of statement.declarationList.declarations) {
            if (!ts.isIdentifier(decl.name) || !decl.initializer) return null;
            const binding = checker.getSymbolAtLocation(decl.name), value = numeric(decl.initializer);
            if (!binding || value === undefined) return null;
            locals.set(binding, value);
          }
        }
        returned = last.expression;
      }
      if (!returned || ts.isStringLiteralLike(returned) ||
          [syntax.NullKeyword, syntax.TrueKeyword, syntax.FalseKeyword].includes(returned.kind)) return { required };
      const value = numeric(returned);
      return value === undefined ? null : { required, value };
    }
    const numericInputs = selectedFunction && numericBody(selectedFunction)?.required;
    function verifiedCall(args, lookup) {
      if (!numericInputs || args.some(ts.isSpreadElement)) return null;
      const values = new Map();
      for (const i of numericInputs) {
        if (!args[i]) return null;
        const value = numericValue(args[i], lookup);
        const type = checker.getTypeAtLocation(selectedFunction.parameters[i]).flags;
        if (value === undefined || type & ts.TypeFlags.NumberLike && typeof value !== "number" ||
            type & ts.TypeFlags.BigIntLike && typeof value !== "bigint") return null;
        values.set(i, value);
      }
      return numericBody(selectedFunction, values);
    }
    const frameWarning = "The function or its inputs may execute code that observes its stack frame; inspect the preview.";
    if (selectedFunction && !numericInputs) applyWarnings.add(frameWarning);
    let checkedNumericCall = false;
    const uses = new Set(editStarts.keys());
    const meaning = ts.SymbolFlags.Value | ts.SymbolFlags.Type | ts.SymbolFlags.Namespace | ts.SymbolFlags.Alias;
    const semanticLocations = [...locations];
    if (lexicalKind) {
      // The emitter may substitute a live import for an unchanged local alias.
      // Its enclosing function's printed source then depends on the export name.
      for (const group of service.findReferences(target, offset) || []) {
        for (const ref of group.references) {
          const id = spanKey(ref.fileName, ref.textSpan.start);
          if (!uses.has(id)) semanticLocations.push(ref);
          uses.add(id);
        }
      }
    }
    if (input.to && (!lexicalKind || ![input.to, name].every(n => /^[a-z][a-zA-Z0-9_]*$/.test(n)))) {
      applyWarnings.add("Automatic TypeScript rename requires an ordinary lower-case-initial module function or primitive constant.");
    }
    const kinds = ts.ScriptElementKind;
    const memberKinds = new Set([kinds.memberFunctionElement, kinds.memberVariableElement, kinds.memberGetAccessorElement,
      kinds.memberSetAccessorElement, kinds.indexSignatureElement, kinds.enumMemberElement]);
    const structuralMember = memberKinds.has(info.kind);
    if (input.to && structuralMember) {
      incomplete = true;
      warnings.push("TypeScript member renames require manual review of subclasses and structural object types.");
    }
    if (input.to && ["arguments", "eval"].includes(input.to)) {
      incomplete = true;
      warnings.push("The proposed name can be an illegal strict-mode binding in a TypeScript or JavaScript module.");
    }
    const isSelectedProperty = property => {
      if (!property) return false;
      if (property.flags & ts.SymbolFlags.Alias) property = checker.getAliasedSymbol(property);
      return (property.declarations || []).some(d => d.name && definitions.some(def =>
        def.fileName === d.getSourceFile().fileName && def.textSpan.start === d.name.getStart()));
    };
    // Native functions can expose their original source. Changing a call site
    // changes the source of every callable that contains that edit, including
    // outer functions, even when their own names did not change.
    const enclosing = new Set(), sourceBindings = new Set();
    let sourceUncertain = false;
    const esModuleFormats = new Set([ts.ModuleKind.ES2015, ts.ModuleKind.ES2020, ts.ModuleKind.ES2022, ts.ModuleKind.ESNext]
      .filter(kind => typeof kind === "number"));
    if (input.to) {
      for (const loc of semanticLocations) {
        const file = program.getSourceFile(loc.fileName);
        if (!file || !editable.has(key(file.fileName))) continue;
        const token = ts.getTokenAtPosition(file, loc.textSpan.start);
        // A native ES module still prints a named import's unedited local
        // binding. Other emit formats can substitute a property read here.
        if (!editStarts.has(spanKey(file.fileName, loc.textSpan.start)) &&
            esModuleFormats.has(program.getEmitModuleFormatOfFile?.(file)) &&
            checker.getSymbolAtLocation(token)?.declarations?.some(ts.isImportSpecifier)) continue;
        for (let node = token; node && !ts.isSourceFile(node); node = node.parent) {
          if (ts.isClassLike(node)) sourceUncertain = true;
          if (ts.isFunctionLike(node) && node.body && node !== selectedFunction) enclosing.add(node);
        }
      }
    }
    function bindingAt(id) {
      const symbol = ts.isShorthandPropertyAssignment(id.parent)
        ? checker.getShorthandAssignmentValueSymbol(id.parent) : checker.getSymbolAtLocation(id);
      return symbol?.flags & ts.SymbolFlags.Alias ? checker.getAliasedSymbol(symbol) : symbol;
    }
    function directSourceCaller(fn) {
      // An inline callback or property can escape through its container. Only
      // track individually named functions and immutable local function values.
      let owner;
      if (ts.isFunctionDeclaration(fn)) owner = fn.name;
      else if ((ts.isArrowFunction(fn) || ts.isFunctionExpression(fn)) && ts.isVariableDeclaration(fn.parent) &&
               ts.isIdentifier(fn.parent.name) && (fn.parent.parent.flags & ts.NodeFlags.Const)) owner = fn.parent.name;
      if (!owner) return false;
      const binding = checker.getSymbolAtLocation(owner);
      if (!binding) return false;
      sourceBindings.add(binding);
      const innerName = fn.name && checker.getSymbolAtLocation(fn.name);
      if (innerName) sourceBindings.add(innerName);
      if (fn.asteriskToken || fn.modifiers?.some(m => m.kind === syntax.AsyncKeyword) ||
          fn.parameters.some(p => !ts.isIdentifier(p.name) || p.initializer || p.dotDotDotToken || p.modifiers?.length)) return false;
      const statements = ts.isBlock(fn.body) && fn.body.statements;
      if (statements && (statements.length !== 1 || !ts.isReturnStatement(statements[0]))) return false;
      let expr = statements ? statements[0].expression : fn.body;
      if (!expr) return false;
      while (ts.isParenthesizedExpression(expr)) expr = expr.expression;
      const constant = id => selectedConstant && isSelectedProperty(bindingAt(id))
        ? numericValue(selectedConstant, () => undefined) : undefined;
      function selectedCall(node) {
        if (!selectedFunction || !ts.isIdentifier(node.expression) || !isSelectedProperty(bindingAt(node.expression))) return null;
        // Even unused arguments are evaluated inside the enclosing frame.
        if (!node.arguments.every(arg => numericValue(arg, constant) !== undefined || ts.isStringLiteralLike(arg) ||
            [syntax.NullKeyword, syntax.TrueKeyword, syntax.FalseKeyword].includes(arg.kind))) return null;
        return verifiedCall(node.arguments, constant);
      }
      if (ts.isCallExpression(expr)) return !!selectedCall(expr);
      return ts.isIdentifier(expr) && isSelectedProperty(bindingAt(expr)) ||
        numericValue(expr, constant, call => selectedCall(call)?.value) !== undefined;
    }
    for (const fn of enclosing) if (!directSourceCaller(fn)) sourceUncertain = true;
    const staticSourceExports = new Set();
    const renamedFiles = new Set(locations.map(loc => key(loc.fileName)));
    const renamedExports = new Set();
    if (input.to) {
      for (const file of program.getSourceFiles()) {
        const id = key(file.fileName);
        if (!editable.has(id)) continue;
        const module = checker.getSymbolAtLocation(file);
        if (!module) continue;
        const exports = checker.getExportsOfModule(module);
        const exposesSource = symbol => sourceBindings.has(symbol.flags & ts.SymbolFlags.Alias ? checker.getAliasedSymbol(symbol) : symbol);
        // Resolved public symbols follow named reexports across unchanged forwarding
        // modules. The native CommonJS default can expose the whole set at runtime.
        if (exports.some(symbol => renamedFiles.has(id) && symbol.getName() === name ||
            isSelectedProperty(symbol) || exposesSource(symbol))) renamedExports.add(id);
        // A literal CommonJS named export remains traceable through TS's alias
        // symbol. Every other use of this namespace or function is still checked.
        if (!sourceBindings.size || file.impliedNodeFormat === ts.ModuleKind.ESNext) continue;
        for (const statement of file.statements) {
          if (!ts.isExpressionStatement(statement) || !ts.isBinaryExpression(statement.expression)) continue;
          const {left, right, operatorToken} = statement.expression;
          if (operatorToken.kind !== syntax.EqualsToken || !ts.isPropertyAccessExpression(left) ||
              !ts.isIdentifier(left.expression) || left.expression.text !== "exports" || !ts.isIdentifier(right)) continue;
          const exported = exports.find(symbol => symbol.getName() === left.name.text);
          if (exported && exposesSource(exported) && bindingAt(left.name) === bindingAt(right)) {
            staticSourceExports.add(left.expression);
            staticSourceExports.add(left.name);
            staticSourceExports.add(right);
          }
        }
      }
    }
    const affectedModules = new Set([...renamedFiles, ...renamedExports]);
    function exposesModuleNamespace(node) {
      // A star can put the entire module object behind any exported name. An
      // import-equals reference can hand out the same object through CommonJS.
      if (ts.isNamespaceImport(node) || ts.isExternalModuleReference(node) ||
          ts.isExportDeclaration(node) && node.moduleSpecifier &&
          (!node.exportClause || !ts.isNamedExports(node.exportClause))) return true;

      const clause = ts.isImportClause(node);
      if (!(clause || ts.isImportSpecifier(node) || ts.isExportSpecifier(node)) || !node.name) return false;
      const binding = checker.getSymbolAtLocation(node.name);
      const resolved = binding?.flags & ts.SymbolFlags.Alias ? checker.getAliasedSymbol(binding) : binding;
      if (resolved?.declarations?.some(d => ts.isSourceFile(d) && affectedModules.has(key(d.fileName)))) return true;

      // In Node, an ES default import from CommonJS can receive module.exports
      // even when TypeScript resolves it to an explicitly declared default.
      // Node also publishes the same object under the explicit "module.exports" marker.
      if (!clause && !["default", "module.exports"].includes((node.propertyName || node.name).text)) return false;
      const declaration = ts.findAncestor(node, parent => ts.isImportDeclaration(parent) || ts.isExportDeclaration(parent));
      if (!declaration?.moduleSpecifier) return false;
      return checker.getSymbolAtLocation(declaration.moduleSpecifier)?.declarations?.some(d =>
        ts.isSourceFile(d) && affectedModules.has(key(d.fileName)) && d.impliedNodeFormat !== ts.ModuleKind.ESNext);
    }
    const processLoaders = new Set(["getBuiltinModule", "mainModule", "binding", "_linkedBinding", "dlopen"]);
    function exposesProcessImport(declaration, aliases) {
      const importing = ts.isImportDeclaration(declaration);
      const bindings = importing ? declaration.importClause?.namedBindings : declaration.exportClause;
      const remember = id => aliases.set(id.text, checker.getSymbolAtLocation(id));
      if (declaration.importClause?.name) remember(declaration.importClause.name);
      if (!bindings) return ts.isExportDeclaration(declaration);
      if (!ts.isNamedImports(bindings) && !ts.isNamedExports(bindings)) return true;
      return bindings.elements.some(spec => {
        const origin = (spec.propertyName || spec.name).text;
        if (importing && origin === "default") {
          remember(spec.name);
          return false;
        }
        return origin === "default" || processLoaders.has(origin);
      });
    }
    function isWrapperVar(declaration) {
      // In native CommonJS the file body is a function. A var that shares a
      // wrapper formal (or its arguments object) redeclares the same binding,
      // including var in a conditional or a destructuring pattern.
      while (ts.isBindingElement(declaration)) declaration = declaration.parent.parent;
      if (!ts.isVariableDeclaration(declaration) || !ts.isVariableDeclarationList(declaration.parent) ||
          declaration.parent.flags & ts.NodeFlags.BlockScoped) return false;
      const scope = ts.findAncestor(declaration.parent, parent => ts.isFunctionLike(parent) ||
        ts.isModuleBlock(parent) || parent.kind === ts.SyntaxKind.ClassStaticBlockDeclaration || ts.isSourceFile(parent));
      return scope && ts.isSourceFile(scope);
    }
    function readsRuntimeNamespace(node, commonJs, ownsRenamedExport, aliases) {
      const wrapperThis = node.kind === ts.SyntaxKind.ThisKeyword;
      if (!wrapperThis) {
        if (!ts.isIdentifier(node)) return false;
        const alias = aliases.get(node.text);
        if (!alias && !["exports", "module", "arguments", "process"].includes(node.text)) return false;
        const parent = node.parent;
        const shorthand = ts.isShorthandPropertyAssignment(parent) && parent.name === node;
        if ((!shorthand && parent.name === node) || parent.propertyName === node || ts.isPartOfTypeNode(node)) return false;
        const binding = shorthand ? checker.getShorthandAssignmentValueSymbol(parent) : checker.getSymbolAtLocation(node);
        // Local parameters and ordinary runtime bindings can shadow these names.
        // An ambient declaration only describes the host-provided wrapper value.
        const processAlias = alias && alias === binding;
        const wrapperBinding = commonJs && ["exports", "module", "arguments"].includes(node.text);
        if (!processAlias && binding?.declarations?.length && binding.declarations.every(d =>
            !ts.isSourceFile(d) && !d.getSourceFile().isDeclarationFile &&
            !(ts.getCombinedModifierFlags(d) & ts.ModifierFlags.Ambient) && !(wrapperBinding && isWrapperVar(d)))) return false;
        if (processAlias || node.text === "process") {
          // Node exposes its module registry through the process object even in ESM.
          // A fixed data property such as process.env does not expose the loader.
          if (ts.isPropertyAccessExpression(parent) && parent.expression === node) return processLoaders.has(parent.name.text);
          if (ts.isElementAccessExpression(parent) && parent.expression === node && ts.isStringLiteralLike(parent.argumentExpression)) {
            return processLoaders.has(parent.argumentExpression.text);
          }
          return true;
        }
        if (!commonJs) return false;
        if (node.text === "exports") return ownsRenamedExport;
        // A child module can inspect the exports of a parent or a loaded sibling.
        if (node.text === "module") return true;
      }
      if (wrapperThis && (!commonJs || !ownsRenamedExport)) return false;
      // An arrow inherits the wrapper's receiver and arguments. A normal function
      // has its own. The compiler also handles class fields and computed names.
      const container = ts.getThisContainer?.(node, false, false);
      return !container || ts.isSourceFile(container);
    }
    const uncertainReferences = [];
    // c["get" + "Item"] is a runtime consumer even when findRenameLocations only sees the declaration.
    for (const file of program.getSourceFiles()) {
      if (!editable.has(key(file.fileName)) ||
          (!input.to && !file.text.includes(name) && !file.text.includes("[") && !file.text.includes("Reflect"))) continue;
      const mayHaveEscapes = file.text.includes("\\u");
      const hasPublicEdits = renamedExports.size > 0 && !file.isDeclarationFile;
      const commonJs = file.impliedNodeFormat !== ts.ModuleKind.ESNext;
      const ownsRenamedExport = renamedExports.has(key(file.fileName));
      const processAliases = new Map();
      if (hasPublicEdits) {
        for (const statement of file.statements) {
          if ((ts.isImportDeclaration(statement) || ts.isExportDeclaration(statement)) &&
              ["node:process", "process"].includes(statement.moduleSpecifier?.text) &&
              exposesProcessImport(statement, processAliases)) {
            applyWarnings.add("A Node process import can expose the runtime module namespace; inspect its consumers before applying.");
          }
        }
      }
      function visit(node) {
        if (input.to && ts.isStringLiteralLike(node)) {
          if (node.parent.moduleSpecifier === node) {
            if (codeModules.has(node.text)) applyWarnings.add("A runtime code-loading module requires manual review.");
            if (!/^\.{1,2}\//.test(node.text)) {
              if (!node.text.startsWith("node:")) {
                applyWarnings.add("Non-relative module resolution for " + node.text + " needs manual review.");
              }
            } else {
              const runtime = path.resolve(path.dirname(file.fileName), node.text);
              const symbol = checker.getSymbolAtLocation(node);
              const resolved = (symbol?.declarations || []).map(decl => key(decl.getSourceFile().fileName));
              const explicit = path.extname(runtime).toLowerCase();
              const family = extensions.find(group => group.includes(explicit)) || [];
              const stem = explicit ? runtime.slice(0, -explicit.length) : runtime;
              const candidates = explicit ? family.map(ext => key(stem + ext)) : extensions.flat().map(ext => key(stem + ext));
              // Directory entry points, loader syntax, path aliases and unknown targets do not establish
              // that the runtime loads the same implementation as this compiler program.
              if (!resolved.length || resolved.some(target => !editable.has(target) || !candidates.includes(target))) {
                applyWarnings.add("Cannot verify relative module resolution for " + node.text + " in " + path.relative(root, file.fileName));
              } else if (!resolved.includes(key(runtime)) && runtimeFile(runtime)) {
                applyWarnings.add("Compiler and runtime resolution differ for " + node.text + " in " + path.relative(root, file.fileName));
              }
            }
          } else if (node.text.split(/[^a-zA-Z0-9_$]+/u).includes(name)) {
            applyWarnings.add("The symbol is also present in runtime string data.");
          }
        }
        if (input.to && ts.isIdentifier(node)) {
          if (!sourceUncertain && sourceBindings.size && !staticSourceExports.has(node) && sourceBindings.has(bindingAt(node))) {
            const parent = node.parent;
            const declaration = parent.name === node && (ts.isFunctionLike(parent) || ts.isVariableDeclaration(parent));
            if (!declaration && !(ts.isCallExpression(parent) && parent.expression === node) &&
                !ts.isImportClause(parent) && !ts.isImportSpecifier(parent) && !ts.isExportSpecifier(parent)) sourceUncertain = true;
          }
          if (mayHaveEscapes && node.getText(file).includes("\\u")) {
            applyWarnings.add("An escaped identifier requires manual verification of its TypeScript binding.");
          }
          if (dynamicNames.has(node.text)) {
            applyWarnings.add("Dynamic JavaScript execution or namespace lookup requires manual review.");
          }
          if (uses.has(spanKey(file.fileName, node.getStart()))) {
            // The scanner decodes Unicode escapes before scope lookup. An
            // existing binding can capture the new name without any type error.
            const bound = checker.resolveName
              ? checker.resolveName(input.to, node, meaning, false)
              : checker.getSymbolsInScope(node, meaning).find(symbol => symbol.getName() === input.to);
            if (bound) applyWarnings.add("The proposed name already resolves to a binding in a reference scope.");
            const parent = node.parent;
            const isTag = (ts.isJsxOpeningElement(parent) || ts.isJsxSelfClosingElement(parent) ||
              ts.isJsxClosingElement(parent)) && parent.tagName === node;
            if (isTag) applyWarnings.add("JSX tag resolution follows component naming conventions; inspect the preview.");
            if (lexicalKind === "function") {
              const expression = ts.isPropertyAccessExpression(parent) && parent.name === node ? parent : node;
              const directCall = ts.isCallExpression(expression.parent) && expression.parent.expression === expression;
              if (directCall && numericInputs?.size) {
                checkedNumericCall = true;
                const args = expression.parent.arguments;
                // An annotation or cast cannot prevent an object from running its
                // valueOf/Symbol.toPrimitive while this frame is active.
                if (!verifiedCall(args, () => undefined)) {
                  applyWarnings.add(frameWarning);
                }
              }
              const binding = (ts.isFunctionDeclaration(parent) || ts.isVariableDeclaration(parent)) && parent.name === node;
              if (!binding && !directCall && !ts.isImportSpecifier(parent) && !ts.isExportSpecifier(parent)) {
                applyWarnings.add("The function is used outside a direct call, named import or named reexport.");
              }
            }
          }
        }
        if (input.to && (exposesModuleNamespace(node) || hasPublicEdits && !staticSourceExports.has(node) && readsRuntimeNamespace(node, commonJs, ownsRenamedExport, processAliases))) {
          applyWarnings.add("A module namespace can expose renamed keys at runtime; inspect its consumers before applying.");
        }
        if (input.to && (ts.isWithStatement(node) || node.kind === ts.SyntaxKind.ImportKeyword)) {
          applyWarnings.add("Dynamic imports and dynamic scopes require manual review.");
        }
        // Comments and unrelated, bound homonyms are harmless. A name on an any-typed
        // receiver cannot be linked to a declaration and may be an actual consumer.
        if (ts.isIdentifier(node) && node.text === name && !editStarts.has(spanKey(file.fileName, node.getStart()))) {
          if (input.to && file.isDeclarationFile) {
            incomplete = true;
            warnings.push("A TypeScript declaration file may publish the old name independently of the runtime export.");
          }
          const bound = checker.getSymbolAtLocation(node);
          if (!bound || !bound.declarations?.length) {
            incomplete = true;
            const ref = describe(file, node.getStart());
            uncertainReferences.push(ref);
            warnings.push(`Unresolved code reference at ${ref.path}:${ref.line}:${ref.column} needs manual review.`);
          }
        }
        let receiver, propertyKey;
        if (ts.isElementAccessExpression(node)) {
          receiver = node.expression;
          propertyKey = node.argumentExpression;
        } else if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)
                   && node.expression.expression.getText(file) === "Reflect"
                   && ["get", "set", "has", "deleteProperty"].includes(node.expression.name.text)) {
          [receiver, propertyKey] = node.arguments;
        }
        if (receiver && propertyKey && !ts.isStringLiteralLike(propertyKey)) {
          const keyType = checker.getTypeAtLocation(propertyKey);
          const type = checker.getTypeAtLocation(receiver);
          const property = checker.getPropertyOfType(type, name);
          const unknownReceiver = (type.flags & (ts.TypeFlags.Any | ts.TypeFlags.Unknown)) !== 0;
          const possibleString = (keyType.flags & (ts.TypeFlags.StringLike | ts.TypeFlags.Any | ts.TypeFlags.Unknown)) !== 0;
          if (!(keyType.isStringLiteral() && keyType.value !== name) && (isSelectedProperty(property) || (unknownReceiver && possibleString))) {
            incomplete = true;
            const row = file.getLineAndCharacterOfPosition(node.getStart()).line + 1;
            warnings.push(`Runtime property lookup at ${path.relative(root, file.fileName)}:${row} needs manual review.`);
          }
        }
        ts.forEachChild(node, visit);
      }
      visit(file);
    }
    if (sourceUncertain) applyWarnings.add("An enclosing callable's source changes and may be observed at runtime; inspect the preview.");
    if (numericInputs?.size && !checkedNumericCall) applyWarnings.add(frameWarning);
    const globalScope = definitions.some(d => {
      const file = program.getSourceFile(d.fileName);
      return file && !ts.isExternalModule(file);
    });
    if (input.to && !incomplete) {
      // Validate the exact edit spans returned by the Language Service. No generated files are written.
      const edits = new Map();
      for (const loc of locations) {
        const id = key(loc.fileName);
        if (!edits.has(id)) edits.set(id, []);
        edits.get(id).push({start: loc.textSpan.start, end: loc.textSpan.start + loc.textSpan.length,
          text: (loc.prefixText || "") + input.to + (loc.suffixText || "")});
      }
      const editableFiles = program.getSourceFiles().filter(f => editable.has(key(f.fileName)));
      // TypeScript suppresses generated-module binding collisions when noEmit is
      // set. Ask the same compiler about JavaScript emission over identical
      // source snapshots, without writing any output or altering the project.
      let validationSource = program;
      const suppressedLines = editableFiles.some(file => file.commentDirectives?.length);
      if (options.noEmit || options.emitDeclarationOnly || options.noCheck || (options.allowJs && !options.checkJs) || suppressedLines) {
        const emitOptions = {...options, noEmit: false, emitDeclarationOnly: false, noCheck: false};
        if (options.allowJs) emitOptions.checkJs = true;
        emitService = ts.createLanguageService({...host, getCompilationSettings: () => emitOptions,
          getScriptSnapshot: p => {
            const original = program.getSourceFile(p);
            const edited = proposed.has(key(p));
            let text = edited ? proposed.get(key(p)) : original?.text;
            if (text === undefined) return host.getScriptSnapshot(p);
            if (original?.commentDirectives?.length && editable.has(key(p))) {
              // Preserve offsets and every other part of the comment. The compiler
              // supplies the ranges in each snapshot, including after a longer rename.
              const file = validationSource.getSourceFile(p);
              const chunks = [];
              let end = 0;
              for (const {range} of file.commentDirectives || []) {
                chunks.push(text.slice(end, range.pos), text.slice(range.pos, range.end)
                  .replace(/@(?=ts-(?:ignore|expect-error)\b)/gi, " "));
                end = range.end;
              }
              text = chunks.join("") + text.slice(end);
            }
            return ts.ScriptSnapshot.fromString(text);
          }});
      }
      const diagnostics = (p, file, emission) => {
        const found = [...p.getSyntacticDiagnostics(file), ...p.getSemanticDiagnostics(file)];
        if (emission) {
          const emitted = emission.getSourceFile(file.fileName);
          if (!emitted || emitted.commentDirectives?.length) {
            incomplete = true;
            warnings.push("Cannot verify unsuppressed compiler diagnostics in " + path.relative(root, file.fileName) + ".");
          } else {
            found.push(...emission.getSyntacticDiagnostics(emitted), ...emission.getSemanticDiagnostics(emitted));
          }
        }
        return found.filter(d => d.category === ts.DiagnosticCategory.Error);
      };
      const signature = (d, offset) => JSON.stringify([d.code, offset, ts.flattenDiagnosticMessageText(d.messageText, " ")]);
      const originalEmission = emitService?.getProgram();
      const before = new Map(editableFiles.map(file => [key(file.fileName),
        new Set(diagnostics(program, file, originalEmission).map(d => signature(d, d.start)))]));
      for (const file of editableFiles) {
        const id = key(file.fileName);
        // A file-wide opt-out overrides even explicit compiler checking options.
        if (file.checkJsDirective?.enabled === false) {
          incomplete = true;
          warnings.push("TypeScript diagnostic suppression in " + path.relative(root, file.fileName) +
            " prevents full compiler validation of the proposed rename.");
        }
        if (!edits.has(id)) continue;
        if (/\.[cm]?jsx?$/i.test(file.fileName) && !options.checkJs && !file.checkJsDirective?.enabled) {
          incomplete = true;
          warnings.push("JavaScript edits require checkJs or a file-level @ts-check for validation.");
        }
        const patches = edits.get(id).sort((a, b) => a.start - b.start);
        let end = 0;
        const parts = [];
        for (const patch of patches) {
          parts.push(file.text.slice(end, patch.start), patch.text);
          end = patch.end;
        }
        parts.push(file.text.slice(end));
        proposed.set(id, parts.join(""));
      }
      function originalOffset(position, patches) {
        let shift = 0;
        for (const patch of patches) {
          if (position < patch.start + shift) break;
          if (position < patch.start + shift + patch.text.length) return patch.start;
          shift += patch.text.length - (patch.end - patch.start);
        }
        return position - shift;
      }
      const checked = service.getProgram();
      validationSource = checked;
      const proposedEmission = emitService?.getProgram();
      for (const file of checked.getSourceFiles()) {
        const id = key(file.fileName);
        if (!editable.has(id)) continue;
        for (const d of diagnostics(checked, file, proposedEmission)) {
          const offset = d.start === undefined ? undefined : originalOffset(d.start, edits.get(id) || []);
          if (!before.get(id)?.has(signature(d, offset))) {
            incomplete = true;
            const row = d.start === undefined ? 1 : file.getLineAndCharacterOfPosition(d.start).line + 1;
            warnings.push(`Proposed rename failed compiler validation at ${path.relative(root, file.fileName)}:${row} (TS${d.code}).`);
          }
        }
      }
    }
    if (applyWarnings.size) {
      incomplete = true;
      warnings.push(...applyWarnings);
    }
    return { engine: "typescript", version: ts.version, symbol: name, references, global_scope: globalScope,
      warnings: [...new Set(warnings)], uncertain_references: uncertainReferences, configuration_inputs: Object.fromEntries(configuration),
      parsed_configs: projectConfig ? {[config]: configuration.get(config)} : {}, edit_snapshots: Object.fromEntries(editSnapshots), incomplete };
  } finally {
    emitService?.dispose();
    service.dispose();
  }
}

try {
  console.log(JSON.stringify(analyze(JSON.parse(fs.readFileSync(0, "utf8")))));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
