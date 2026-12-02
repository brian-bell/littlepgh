// Renders tiles of an area's textured 3D scene (see build_scene.py).
//   node suburb/render_tiles.mjs <area folder> [r,c ...]     -> <area>/out_model/render/<r>_<c>.png
import { createRequire } from 'node:module';
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
const { chromium } = createRequire( import.meta.url )( 'playwright' );

const HERE = path.dirname( fileURLToPath( import.meta.url ) );
const AREA = path.resolve( process.argv[ 2 ] );
const only = process.argv.length > 3 ? new Set( process.argv.slice( 3 ) ) : null;
const A = JSON.parse( fs.readFileSync( path.join( AREA, 'area.json' ), 'utf8' ) );

const bundle = path.join( HERE, '..', 'dist', 'suburb-render-page.js' );
await build( { entryPoints: [ path.join( HERE, 'render-page.js' ) ], bundle: true, format: 'esm', outfile: bundle, logLevel: 'warning' } );
const files = { '/page.js': [ bundle, 'text/javascript' ], '/scene.json': [ path.join( AREA, 'scene.json' ), 'application/json' ], '/ortho.jpg': [ path.join( AREA, 'ortho.jpg' ), 'image/jpeg' ] };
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

const { renderPx, overlapPx, metersPerPx, grid } = A;
const stepPx = renderPx - overlapPx;
const totalW = stepPx * ( grid.cols - 1 ) + renderPx, totalH = stepPx * ( grid.rows - 1 ) + renderPx;
for ( let r = 0; r < grid.rows; r ++ ) for ( let c = 0; c < grid.cols; c ++ ) {

	if ( only && ! only.has( `${ r },${ c }` ) ) continue;
	const sx = ( c * stepPx + renderPx / 2 - totalW / 2 ) * metersPerPx;
	const sy = - ( r * stepPx + renderPx / 2 - totalH / 2 ) * metersPerPx;
	const url = await page.evaluate( a => window.renderView( a ), { sx, sy, widthM: renderPx * metersPerPx, heightM: renderPx * metersPerPx, pxW: renderPx, pxH: renderPx } );
	const file = path.join( AREA, 'out_model', 'render', `${ r }_${ c }.png` );
	fs.mkdirSync( path.dirname( file ), { recursive: true } );
	fs.writeFileSync( file, Buffer.from( url.split( ',' )[ 1 ], 'base64' ) );
	console.log( 'tile', `${ r },${ c }` );

}
await browser.close();
server.close();
