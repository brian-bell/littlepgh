// Renders the tile grid from Google's Photorealistic 3D Tiles.
//   node render.mjs overview        one low-res image of the whole grid area (cheap placement check)
//   node render.mjs tiles [r,c ...] the 2048px colour + depth tiles (all, or the listed row,col pairs)
//   node render.mjs list <jobs.json> tiles at explicit screen positions: [{ "out": "<png path>", "sx": m, "sy": m }]
//                                   Existing files are skipped and a tile is only saved once every
//                                   3D tile it needs has loaded, so an interrupted run can be repeated.
// Auth: set GOOGLE_MAPS_API_KEY, or leave it unset when a network proxy injects X-Goog-Api-Key.
import { createRequire } from 'node:module';
const { chromium } = createRequire( import.meta.url )( 'playwright' );
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const ROOT = path.dirname( fileURLToPath( import.meta.url ) );
const cfg = JSON.parse( fs.readFileSync( process.env.CONFIG || path.join( ROOT, 'config.json' ), 'utf8' ) );
const [ mode = 'overview', ...rest ] = process.argv.slice( 2 );
const OUTDIR = process.env.OUTDIR || 'out';   // folder under the project for this run's images
const realKey = process.env.GOOGLE_MAPS_API_KEY || '';

await build( { entryPoints: [ path.join( ROOT, 'src/render-page.js' ) ], bundle: true, format: 'esm', outfile: path.join( ROOT, 'dist/render-page.js' ), logLevel: 'warning' } );

const DRACO = path.join( ROOT, 'node_modules/three/examples/jsm/libs/draco/gltf' );
const TYPES = { '.js': 'text/javascript', '.wasm': 'application/wasm', '.html': 'text/html' };
const server = http.createServer( ( req, res ) => {

	const u = new URL( req.url, 'http://x' ).pathname;
	let file = null;
	if ( u === '/' ) return res.writeHead( 200, { 'content-type': 'text/html' } ).end( '<!doctype html><body style="margin:0"><canvas id="c"></canvas><script type="module" src="/render-page.js"></script>' );
	if ( u === '/render-page.js' ) file = path.join( ROOT, 'dist/render-page.js' );
	if ( u.startsWith( '/draco/' ) ) file = path.join( DRACO, path.basename( u ) );
	if ( ! file || ! fs.existsSync( file ) ) return res.writeHead( 404 ).end();
	res.writeHead( 200, { 'content-type': TYPES[ path.extname( file ) ] || 'application/octet-stream' } ).end( fs.readFileSync( file ) );

} );
await new Promise( r => server.listen( 0, '127.0.0.1', r ) );
const port = server.address().port;

const proxy = process.env.HTTPS_PROXY || process.env.https_proxy;
const browser = await chromium.launch( {
	proxy: proxy ? { server: proxy, bypass: '127.0.0.1,localhost' } : undefined,
	args: [ '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist' ],
} );
const page = await browser.newPage( { viewport: { width: 1024, height: 1024 }, deviceScaleFactor: 1 } );
page.on( 'pageerror', e => console.error( 'pageerror', e.message ) );
const failed = new Map();
page.on( 'response', r => { if ( r.status() >= 400 ) failed.set( r.status(), ( failed.get( r.status() ) || 0 ) + 1 ); } );
if ( ! realKey ) {

	// The proxy supplies the key as a header, so drop the placeholder query key.
	await page.route( 'https://tile.googleapis.com/**', route => {

		const u = new URL( route.request().url() );
		u.searchParams.delete( 'key' );
		route.continue( { url: u.toString() } );

	} );

}

await page.goto( `http://127.0.0.1:${ port }/` );
await page.waitForFunction( 'window.sceneReady === true' );
await page.evaluate( ( [ c, k ] ) => window.initScene( c, k ), [ cfg, realKey || 'proxy-injected' ] );
{

	const res = await page.evaluate( u => fetch( u ).then( r => ( { ok: r.ok, status: r.status } ), e => ( { ok: false, status: String( e ) } ) ), 'https://tile.googleapis.com/v1/3dtiles/root.json?key=' + ( realKey || 'proxy-injected' ) );
	if ( ! res.ok ) {

		console.error( `Google 3D Tiles refused the request (HTTP ${ res.status }). Check the Maps key and that the Map Tiles API is enabled.` );
		await browser.close(); server.close(); process.exit( 2 );

	}

}

const { renderPx, overlapPx, metersPerPx, grid } = cfg;
const stepPx = renderPx - overlapPx;
const totalW = stepPx * ( grid.cols - 1 ) + renderPx, totalH = stepPx * ( grid.rows - 1 ) + renderPx;
const save = ( dataUrl, file ) => { fs.mkdirSync( path.dirname( file ), { recursive: true } ); fs.writeFileSync( file, Buffer.from( dataUrl.split( ',' )[ 1 ], 'base64' ) ); };
const report = ( label, out ) => console.log( label, 'settled=' + out.settled, 'visible=' + out.visible, 'failed=' + JSON.stringify( [ ...failed ] ), out.errors.length ? 'errors=' + JSON.stringify( out.errors ) : '' );

if ( mode === 'overview' ) {

	// Whole grid area plus a margin, at low resolution and a coarser level of detail.
	const margin = 1.5, px = 1536;
	const out = await page.evaluate( a => window.renderView( a ), {
		sx: 0, sy: 0, widthM: totalW * metersPerPx * margin, heightM: totalH * metersPerPx * margin,
		pxW: px, pxH: Math.round( px * totalH / totalW ), timeoutMs: 180000,
	} );
	report( 'overview', out );
	save( out.color, path.join( ROOT, OUTDIR, 'overview.png' ) );
	fs.writeFileSync( path.join( ROOT, OUTDIR, 'overview.json' ), JSON.stringify( { margin, px, totalW, totalH, metersPerPx } ) );

} else if ( mode === 'list' ) {

	const jobs = JSON.parse( fs.readFileSync( rest[ 0 ], 'utf8' ) ).filter( j => ! fs.existsSync( j.out ) );
	let unsettled = 0;
	for ( const [ n, j ] of jobs.entries() ) {

		const out = await page.evaluate( a => window.renderView( a ), {
			sx: j.sx, sy: j.sy, widthM: renderPx * metersPerPx, heightM: renderPx * metersPerPx, pxW: renderPx, pxH: renderPx,
		} );
		report( `${ n + 1 }/${ jobs.length } ${ path.basename( j.out ) }`, out );
		if ( ! out.settled ) { unsettled ++; continue; }
		save( out.color, j.out + '.part' );
		fs.renameSync( j.out + '.part', j.out );

	}
	if ( unsettled ) { console.error( `${ unsettled } tiles did not finish loading; run again to retry them` ); process.exitCode = 3; }

} else {

	const only = rest.length ? new Set( rest ) : null;
	for ( let r = 0; r < grid.rows; r ++ ) for ( let c = 0; c < grid.cols; c ++ ) {

		if ( only && ! only.has( `${ r },${ c }` ) ) continue;
		// Tile centre in screen metres; row 0 is the top of the picture (farthest from the camera).
		const sx = ( c * stepPx + renderPx / 2 - totalW / 2 ) * metersPerPx;
		const sy = - ( r * stepPx + renderPx / 2 - totalH / 2 ) * metersPerPx;
		const out = await page.evaluate( a => window.renderView( a ), {
			sx, sy, widthM: renderPx * metersPerPx, heightM: renderPx * metersPerPx, pxW: renderPx, pxH: renderPx, depth: true,
		} );
		report( `tile ${ r },${ c }`, out );
		save( out.color, path.join( ROOT, OUTDIR, `render/${ r }_${ c }.png` ) );
		save( out.depth, path.join( ROOT, OUTDIR, `depth/${ r }_${ c }.png` ) );

	}

}

await browser.close();
server.close();
