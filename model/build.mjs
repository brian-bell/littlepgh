// Bundles the model into one self-contained page: site/model.html (script and scene data inlined).
import { build } from 'esbuild';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname( fileURLToPath( import.meta.url ) );
const res = await build( {
	entryPoints: [ path.join( HERE, 'src/main.js' ) ], bundle: true, format: 'esm', minify: true, write: false,
	loader: { '.json': 'json' }, logLevel: 'warning',
} );
const js = res.outputFiles[ 0 ].text.replace( /<\/script/g, '<\\/script' );
const html = fs.readFileSync( path.join( HERE, 'template.html' ), 'utf8' ).replace( '/*__BUNDLE__*/', () => js );
const out = path.join( HERE, '..', 'site', 'model.html' );
fs.writeFileSync( out, html );
// A second copy without the document wrapper, for publishing as an Artifact.
const bare = html.replace( /<!doctype html>\s*|<\/?html[^>]*>\s*|<\/?head>\s*|<\/?body>\s*|<meta charset[^>]*>\s*|<meta name="viewport"[^>]*>\s*/g, '' );
fs.mkdirSync( path.join( HERE, 'artifact' ), { recursive: true } );
fs.writeFileSync( path.join( HERE, 'artifact', 'little-pgh-model.html' ), bare );
console.log( 'wrote', out, ( html.length / 1e6 ).toFixed( 2 ), 'MB' );
