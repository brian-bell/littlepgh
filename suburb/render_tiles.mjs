// Renders one chunk's tiles from its textured 3D scene (see build_scene.py).
//   node suburb/render_tiles.mjs <area folder> <chunk> [r_c ...]   -> <area>/out/render/<r>_<c>.png
// Renders every tile of the chunk, or only the listed ones. Existing tiles are skipped.
import { createRequire } from 'node:module';
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
const { chromium } = createRequire( import.meta.url )( 'playwright' );

const HERE = path.dirname( fileURLToPath( import.meta.url ) );
const AREA = path.resolve( process.argv[ 2 ] );
const CHUNK = process.argv[ 3 ];
const only = process.argv.length > 4 ? new Set( process.argv.slice( 4 ) ) : null;
const A = JSON.parse( fs.readFileSync( path.join( AREA, 'area.json' ), 'utf8' ) );
const G = JSON.parse( fs.readFileSync( path.join( AREA, 'grid.json' ), 'utf8' ) );
const DIR = path.join( AREA, 'chunks', CHUNK );
const S = JSON.parse( fs.readFileSync( path.join( DIR, 'scene.json' ), 'utf8' ) );

const byName = new Map( G.tiles.map( t => [ `${ t.r }_${ t.c }`, t ] ) );
const todo = G.chunks[ CHUNK ].tiles
	.filter( n => ! only || only.has( n ) )
	.map( n => ( { name: n, ...byName.get( n ), file: path.join( AREA, 'out', 'render', `${ n }.png` ) } ) )
	.filter( t => ! fs.existsSync( t.file ) );
if ( ! todo.length ) { console.log( 'nothing to render' ); process.exit( 0 ); }

const bundle = path.join( HERE, '..', 'dist', 'suburb-render-page.js' );
await build( { entryPoints: [ path.join( HERE, 'render-page.js' ) ], bundle: true, format: 'esm', outfile: bundle, logLevel: 'warning' } );
const files = { '/page.js': [ bundle, 'text/javascript' ], '/scene.json': [ path.join( DIR, 'scene.json' ), 'application/json' ], '/photo.jpg': [ path.join( DIR, 'photo.jpg' ), 'image/jpeg' ] };
const server = http.createServer( ( req, res ) => {

	const u = new URL( req.url, 'http://x' ).pathname;
	if ( u === '/' ) return res.writeHead( 200, { 'content-type': 'text/html' } ).end( '<!doctype html><body style="margin:0"><canvas id="c"></canvas><script type="module" src="/page.js"></script>' );
	if ( ! files[ u ] ) return res.writeHead( 404 ).end();
	res.writeHead( 200, { 'content-type': files[ u ][ 1 ] } ).end( fs.readFileSync( files[ u ][ 0 ] ) );

} );
await new Promise( r => server.listen( 0, '127.0.0.1', r ) );

const browser = await chromium.launch( { args: [ '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist' ] } );
const page = await browser.newPage( { viewport: { width: 1024, height: 1024 }, deviceScaleFactor: 1 } );
page.on( 'pageerror', e => console.error( 'pageerror', e.message ) );
await page.goto( `http://127.0.0.1:${ server.address().port }/` );
await page.waitForFunction( 'window.sceneReady === true' );
console.log( 'scene', JSON.stringify( await page.evaluate( () => window.initScene() ) ) );

// The scene is centred on the chunk: shift each tile's screen position by the centre's.
const { renderPx, metersPerPx } = A;
const sinp = Math.sin( A.view.pitchDeg * Math.PI / 180 );
const [ Oa, Ob ] = S.centre;
for ( const t of todo ) {

	const url = await page.evaluate( a => window.renderView( a ), {
		sx: t.sx - Oa, sy: t.sy - Ob * sinp, widthM: renderPx * metersPerPx, heightM: renderPx * metersPerPx, pxW: renderPx, pxH: renderPx,
	} );
	fs.mkdirSync( path.dirname( t.file ), { recursive: true } );
	fs.writeFileSync( t.file + '.part', Buffer.from( url.split( ',' )[ 1 ], 'base64' ) );
	fs.renameSync( t.file + '.part', t.file );
	console.log( 'tile', t.name );

}
await browser.close();
server.close();
