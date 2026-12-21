import TreeSitter from '@vscode/tree-sitter-wasm';
import { fileURLToPath } from 'node:url';
import manifest from './package.json' with { type:'json' };

// Called only in the time- and memory-limited static worker. Grammar names
// come from the bundled manifest, never a path supplied by the model.
export async function inspectSource(source, format) {
  if (!Object.values(manifest.sourceGrammars).includes(format)) throw Error('Unsupported grammar.');
  const {Parser, Language} = TreeSitter;
  await Parser.init();
  const grammar = new URL('./tree-sitter-'+format+'.wasm', import.meta.resolve('@vscode/tree-sitter-wasm'));
  const parser = new Parser();
  let tree;
  try {
    parser.setLanguage(await Language.load(fileURLToPath(grammar)));
    tree = parser.parse(source);
    if (!tree) throw Error('Parser could not read source.');
    const symbols = [];
    const cursor = tree.walk();
    try {
      do {
        const node = cursor.currentNode;
        if (node.isMissing || node.isError) {
          const {row,column} = node.startPosition;
          throw Error(format+' '+(row+1)+':'+(column+1)+': '+(node.isMissing?'missing '+node.type:'invalid syntax'));
        }
        if (symbols.length<500 && /function|method|class|struct|interface|declaration/.test(node.type)) {
          const name = node.childForFieldName('name');
          if (name) symbols.push({name:name.text.slice(0,100),line:node.startPosition.row+1,endLine:node.endPosition.row+1});
        }
        if ((node.hasError || symbols.length<500) && cursor.gotoFirstChild()) continue;
        while (!cursor.gotoNextSibling()) if (!cursor.gotoParent()) return symbols;
      } while (true);
    } finally { cursor.delete(); }
  } finally { tree?.delete(); parser.delete(); }
}
