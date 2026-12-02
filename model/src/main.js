// Little PGH, option A: the city built from OpenStreetMap data as a stylised three.js model.
// World units are metres: x east, y north, z up. The river surface is z = 0.
import * as THREE from 'three';
import { MapControls } from 'three/examples/jsm/controls/MapControls.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import SCENE from '../scene.json';

const TERR = SCENE.terrain;
const TZ = ( () => {                                      // terrain heights, stored as tenths of a metre
	const bin = atob( TERR.z ), a = new Int16Array( bin.length / 2 );
	for ( let i = 0; i < a.length; i ++ ) a[ i ] = bin.charCodeAt( 2 * i ) | ( bin.charCodeAt( 2 * i + 1 ) << 8 );
	return Float32Array.from( a, v => v / 10 );
} )();
// Ground height above the river at any point (bilinear between grid points).
function ground( x, y ) {

	const fx = Math.min( Math.max( ( x - TERR.x0 ) / TERR.cell, 0 ), TERR.w - 1.001 ), fy = Math.min( Math.max( ( y - TERR.y0 ) / TERR.cell, 0 ), TERR.h - 1.001 );
	const ix = Math.floor( fx ), iy = Math.floor( fy ), tx = fx - ix, ty = fy - iy, k = iy * TERR.w + ix;
	return ( TZ[ k ] * ( 1 - tx ) + TZ[ k + 1 ] * tx ) * ( 1 - ty ) + ( TZ[ k + TERR.w ] * ( 1 - tx ) + TZ[ k + TERR.w + 1 ] * tx ) * ty;

}
const C = {
	sky: 0xe9e4d8, water: 0x4f9fae, land: 0xd9d2c2, grass: 0x93c26e, wood: 0x79ad5f, pitch: 0x7fb765,
	parking: 0xbdb9b0, plaza: 0xe4dccb, road: 0x6f7279, deck: 0xa9a59c, foot: 0xe9e2d2, rail: 0x8a7f72,
	fascia: 0x8f8b83, pier: 0xb7b2a8, arch: 0xe2b33c, trunk: 0x7a5a3c,
};
const TINTS = [ 0xe9ddc9, 0xdccdb4, 0xc9a680, 0xb9694e, 0xa85c44, 0xc7c9cc, 0xaeb4ba, 0x97a4b1, 0xd8c6a6, 0xbfae98 ];
const GLASS = [ 0x7f97ab, 0x6f8799, 0x8aa3b3, 0x5f7486 ];

// ---------- helpers ----------
function hash( n ) { const s = Math.sin( n * 127.1 + 311.7 ) * 43758.5453; return s - Math.floor( s ); }

function shapeOf( ringsXY ) {

	const s = new THREE.Shape( ringsXY[ 0 ].map( p => new THREE.Vector2( p[ 0 ], p[ 1 ] ) ) );
	for ( let i = 1; i < ringsXY.length; i ++ ) s.holes.push( new THREE.Path( ringsXY[ i ].map( p => new THREE.Vector2( p[ 0 ], p[ 1 ] ) ) ) );
	return s;

}

// Flat coloured ground layer at height z.
function flatLayer( polys, z, color, receive = true ) {

	if ( ! polys.length ) return null;
	const g = mergeGeometries( polys.map( r => new THREE.ShapeGeometry( shapeOf( r ) ) ) );
	g.translate( 0, 0, z );
	const m = new THREE.Mesh( g, new THREE.MeshLambertMaterial( { color } ) );
	m.receiveShadow = receive;
	return m;

}

function colored( geometry, color ) {

	const g = geometry.index ? geometry.toNonIndexed() : geometry;
	const n = g.attributes.position.count, a = new Float32Array( n * 3 ), c = new THREE.Color( color );
	for ( let i = 0; i < n; i ++ ) { a[ i * 3 ] = c.r; a[ i * 3 + 1 ] = c.g; a[ i * 3 + 2 ] = c.b; }
	g.setAttribute( 'color', new THREE.BufferAttribute( a, 3 ) );
	g.deleteAttribute( 'uv' );
	return g;

}

// ---------- renderer, camera, light ----------
const renderer = new THREE.WebGLRenderer( { antialias: true, preserveDrawingBuffer: true } );
renderer.setPixelRatio( Math.min( window.devicePixelRatio, 2 ) );
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
document.getElementById( 'map' ).appendChild( renderer.domElement );

const scene = new THREE.Scene();
scene.background = new THREE.Color( C.sky );
const camera = new THREE.OrthographicCamera( - 1, 1, 1, - 1, 10, 9000 );
camera.up.set( 0, 0, 1 );

const hemi = new THREE.HemisphereLight( 0xffffff, 0xb9b2a0, 1.6 );
hemi.position.set( 0, 0, 1 );
scene.add( hemi );
const sun = new THREE.DirectionalLight( 0xfff2dc, 2.4 );
sun.castShadow = true;
sun.shadow.mapSize.set( 4096, 4096 );
sun.shadow.bias = - 0.0004;
sun.shadow.normalBias = 0.6;
const [ bx0, by0, bx1, by1 ] = SCENE.bounds;
const mid = new THREE.Vector3( ( bx0 + bx1 ) / 2, ( by0 + by1 ) / 2, 0 );
const span = Math.hypot( bx1 - bx0, by1 - by0 ) / 2;
Object.assign( sun.shadow.camera, { left: - span, right: span, top: span, bottom: - span, near: 100, far: 6000 } );
sun.target.position.copy( mid );
scene.add( sun, sun.target );

// ---------- ground ----------
const water = flatLayer( [ [ [ [ bx0 - 400, by0 - 400 ], [ bx1 + 400, by0 - 400 ], [ bx1 + 400, by1 + 400 ], [ bx0 - 400, by1 + 400 ] ] ] ], 0, C.water );
scene.add( water );
{

	// One mesh for the ground, shaped by the LiDAR heights, with the ground cover painted on as a texture.
	const { w, h, cell } = TERR, pos = new Float32Array( w * h * 3 ), uv = new Float32Array( w * h * 2 );
	for ( let j = 0; j < h; j ++ ) for ( let i = 0; i < w; i ++ ) {

		const k = j * w + i;
		pos[ k * 3 ] = TERR.x0 + i * cell; pos[ k * 3 + 1 ] = TERR.y0 + j * cell; pos[ k * 3 + 2 ] = TZ[ k ];

	}
	for ( const [ k, x, y ] of TERR.snaps ) { pos[ k * 3 ] = x; pos[ k * 3 + 1 ] = y; }     // points pulled onto the shoreline
	const spanX = ( w - 1 ) * cell, spanY = ( h - 1 ) * cell;
	for ( let k = 0; k < w * h; k ++ ) { uv[ k * 2 ] = ( pos[ k * 3 ] - TERR.x0 ) / spanX; uv[ k * 2 + 1 ] = ( pos[ k * 3 + 1 ] - TERR.y0 ) / spanY; }
	const idx = new Uint32Array( ( w - 1 ) * ( h - 1 ) * 6 );
	let n = 0;
	for ( let j = 0; j < h - 1; j ++ ) for ( let i = 0; i < w - 1; i ++ ) {

		const a = j * w + i, b = a + 1, c = a + w, d = c + 1;
		idx[ n ++ ] = a; idx[ n ++ ] = b; idx[ n ++ ] = d; idx[ n ++ ] = a; idx[ n ++ ] = d; idx[ n ++ ] = c;

	}
	const g = new THREE.BufferGeometry();
	g.setAttribute( 'position', new THREE.BufferAttribute( pos, 3 ) );
	g.setAttribute( 'uv', new THREE.BufferAttribute( uv, 2 ) );
	g.setIndex( new THREE.BufferAttribute( idx, 1 ) );
	g.computeVertexNormals();

	const cv = document.createElement( 'canvas' );
	cv.width = 4096; cv.height = Math.round( 4096 * spanY / spanX );
	const cx = cv.getContext( '2d' ), sx = cv.width / spanX, sy = cv.height / spanY;
	const hex = c => '#' + c.toString( 16 ).padStart( 6, '0' );
	cx.fillStyle = hex( C.land ); cx.fillRect( 0, 0, cv.width, cv.height );
	const paint = ( polys, color ) => {

		cx.fillStyle = hex( color ); cx.beginPath();
		for ( const rings of polys ) for ( const ring of rings ) {

			ring.forEach( ( p, i ) => { const X = ( p[ 0 ] - TERR.x0 ) * sx, Y = cv.height - ( p[ 1 ] - TERR.y0 ) * sy; if ( i ) cx.lineTo( X, Y ); else cx.moveTo( X, Y ); } );
			cx.closePath();

		}
		cx.fill( 'evenodd' );

	};
	paint( SCENE.parking, C.parking ); paint( SCENE.plaza, C.plaza ); paint( SCENE.grass, C.grass ); paint( SCENE.wood, C.wood ); paint( SCENE.pitch, C.pitch ); paint( SCENE.ponds, 0x6fb7c4 );
	const tex = new THREE.CanvasTexture( cv );
	tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 8;
	const land = new THREE.Mesh( g, new THREE.MeshLambertMaterial( { map: tex } ) );
	land.receiveShadow = true; land.castShadow = true;
	scene.add( land );

}
{

	const g = SCENE.piers.length && mergeGeometries( SCENE.piers.map( r => new THREE.ExtrudeGeometry( shapeOf( r ), { depth: 1.6, bevelEnabled: false } ) ) );
	if ( g ) { const m = new THREE.Mesh( g, new THREE.MeshLambertMaterial( { color: C.plaza } ) ); m.castShadow = m.receiveShadow = true; scene.add( m ); }

}

// ---------- roads ----------
const ORDER = { footway: 0, path: 0, steps: 0, cycleway: 0, pedestrian: 0, track: 0, service: 1, rail: 1 };
function ribbon( pts, width, zLift ) {

	// A strip of quads following the centre line, plus side faces where the road is raised.
	const pos = [], left = [], right = [];
	for ( let i = 0; i < pts.length; i ++ ) {

		const a = pts[ Math.max( 0, i - 1 ) ], b = pts[ Math.min( pts.length - 1, i + 1 ) ];
		let dx = b[ 0 ] - a[ 0 ], dy = b[ 1 ] - a[ 1 ];
		const l = Math.hypot( dx, dy ) || 1; dx /= l; dy /= l;
		const p = pts[ i ], h = width / 2;
		// On the ground each edge takes its own ground height, so a road never sinks into a slope.
		const lx = p[ 0 ] - dy * h, ly = p[ 1 ] + dx * h, rx = p[ 0 ] + dy * h, ry = p[ 1 ] - dx * h, up = p[ 3 ] > 0.6;
		left.push( [ lx, ly, ( up ? p[ 2 ] : Math.max( ground( lx, ly ), 0.3 ) + p[ 3 ] ) + zLift ] );
		right.push( [ rx, ry, ( up ? p[ 2 ] : Math.max( ground( rx, ry ), 0.3 ) + p[ 3 ] ) + zLift ] );

	}
	const quad = ( a, b, c, d ) => pos.push( ...a, ...b, ...c, ...a, ...c, ...d );
	const side = [];
	for ( let i = 0; i < pts.length - 1; i ++ ) {

		quad( right[ i ], right[ i + 1 ], left[ i + 1 ], left[ i ] );
		if ( Math.max( pts[ i ][ 3 ], pts[ i + 1 ][ 3 ] ) > 0.6 ) {

			const drop = p => [ p[ 0 ], p[ 1 ], p[ 2 ] - 1.4 ];
			const q = ( a, b ) => side.push( ...a, ...b, ...drop( b ), ...a, ...drop( b ), ...drop( a ) );
			q( left[ i ], left[ i + 1 ] ); q( right[ i + 1 ], right[ i ] );

		}

	}
	return { pos, side };

}
{

	const top = { road: [], deck: [], foot: [], rail: [] }, sides = [], pillars = [];
	for ( const r of SCENE.roads ) {

		for ( const p of r.p ) if ( p[ 3 ] <= 0.6 ) p[ 2 ] = Math.max( ground( p[ 0 ], p[ 1 ] ), 0.3 ) + p[ 3 ];   // sit exactly on the terrain mesh
		const raised = r.p.some( p => p[ 3 ] > 0.6 );
		const cls = r.k === 'rail' ? 'rail' : ( ORDER[ r.k ] === 0 ? 'foot' : ( raised && r.d ? 'deck' : 'road' ) );
		const lift = 0.14 + ( ORDER[ r.k ] === 0 ? 0 : ORDER[ r.k ] === 1 ? 0.03 : 0.06 );
		const { pos, side } = ribbon( r.p, r.k === 'rail' ? 3 : r.w, lift );
		top[ cls ].push( ...pos ); sides.push( ...side );
		if ( r.d ) {

			let run = 20;
			for ( let i = 0; i < r.p.length - 1; i ++ ) {

				const a = r.p[ i ], b = r.p[ i + 1 ], len = Math.hypot( b[ 0 ] - a[ 0 ], b[ 1 ] - a[ 1 ] );
				for ( let d = run; d < len; d += 38 ) {

					const t = d / len, z = a[ 2 ] + ( b[ 2 ] - a[ 2 ] ) * t;
					const px = a[ 0 ] + ( b[ 0 ] - a[ 0 ] ) * t, py = a[ 1 ] + ( b[ 1 ] - a[ 1 ] ) * t, base = ground( px, py );
					if ( z - 1.4 - base > 3 ) pillars.push( [ px, py, base, z - 1.4 - base ] );

				}
				run = ( ( run - len ) % 38 + 38 ) % 38;

			}

		}

	}
	const add = ( arr, color, cast ) => {

		if ( ! arr.length ) return;
		const g = new THREE.BufferGeometry();
		g.setAttribute( 'position', new THREE.Float32BufferAttribute( arr, 3 ) );
		g.computeVertexNormals();
		const m = new THREE.Mesh( g, new THREE.MeshLambertMaterial( { color, side: THREE.DoubleSide } ) );
		m.receiveShadow = true; m.castShadow = cast;
		scene.add( m );

	};
	add( top.road, C.road, false ); add( top.deck, C.deck, true ); add( top.foot, C.foot, false ); add( top.rail, C.rail, false ); add( sides, C.fascia, true );
	if ( pillars.length ) {

		const im = new THREE.InstancedMesh( new THREE.BoxGeometry( 1.8, 1.8, 1 ), new THREE.MeshLambertMaterial( { color: C.pier } ), pillars.length );
		const o = new THREE.Object3D();
		pillars.forEach( ( p, i ) => { o.position.set( p[ 0 ], p[ 1 ], p[ 2 ] + p[ 3 ] / 2 ); o.scale.set( 1, 1, p[ 3 ] ); o.updateMatrix(); im.setMatrixAt( i, o.matrix ); } );
		im.castShadow = true;
		scene.add( im );

	}

}

// ---------- buildings ----------
let wallMat = null;
{

	const walls = [], roofs = [], lines = [];
	const BAY = 3.4, FLOOR = 3.7;
	const css = new THREE.Color();
	SCENE.buildings.forEach( ( b, i ) => {

		const tall = b.h > 70;
		let tint = tall ? GLASS[ Math.floor( hash( i ) * GLASS.length ) ] : TINTS[ Math.floor( hash( i ) * TINTS.length ) ];
		if ( b.c ) { try { css.set( b.c ); tint = css.getHex(); } catch ( e ) { /* unknown colour name */ } }
		const wallC = new THREE.Color( tint ), roofC = new THREE.Color( tint ).lerp( new THREE.Color( 0x8c8f93 ), 0.55 );
		const blocks = [ { rings: b.p, z0: b.g + b.b, z1: b.g + b.h } ];
		if ( b.t ) blocks.push( { rings: b.t, z0: b.g + b.h, z1: b.g + b.h + 4.5 } );
		for ( const blk of blocks ) {

			const g = new THREE.ExtrudeGeometry( shapeOf( blk.rings ), { depth: blk.z1 - blk.z0, bevelEnabled: false } );
			g.translate( 0, 0, blk.z0 );
			const e = new THREE.EdgesGeometry( g, 35 );
			lines.push( e );
			const ng = g.toNonIndexed(); ng.computeVertexNormals();
			const P = ng.attributes.position, N = ng.attributes.normal;
			const wall = { p: [], uv: [], c: [] }, roof = { p: [], c: [] };
			for ( let v = 0; v < P.count; v += 3 ) {

				const isWall = Math.abs( N.getZ( v ) ) < 0.5;
				for ( let k = v; k < v + 3; k ++ ) {

					const x = P.getX( k ), y = P.getY( k ), z = P.getZ( k );
					if ( isWall ) {

						// Window grid: u runs along the wall, v counts floors.
						const tx = - N.getY( v ), ty = N.getX( v );
						wall.p.push( x, y, z ); wall.uv.push( ( x * tx + y * ty ) / BAY, ( z - blk.z0 ) / FLOOR );
						wall.c.push( wallC.r, wallC.g, wallC.b );

					} else {

						roof.p.push( x, y, z ); roof.c.push( roofC.r, roofC.g, roofC.b );

					}

				}

			}
			walls.push( wall ); roofs.push( roof );

		}

	} );
	const build = ( parts, withUV ) => {

		const g = new THREE.BufferGeometry();
		g.setAttribute( 'position', new THREE.Float32BufferAttribute( parts.flatMap( p => p.p ), 3 ) );
		g.setAttribute( 'color', new THREE.Float32BufferAttribute( parts.flatMap( p => p.c ), 3 ) );
		if ( withUV ) g.setAttribute( 'uv', new THREE.Float32BufferAttribute( parts.flatMap( p => p.uv ), 2 ) );
		g.computeVertexNormals();
		return g;

	};
	// One window cell: wall colour with a darker pane. Tiled across every wall.
	const cv = document.createElement( 'canvas' ); cv.width = cv.height = 64;
	const cx = cv.getContext( '2d' );
	cx.fillStyle = '#ffffff'; cx.fillRect( 0, 0, 64, 64 );
	cx.fillStyle = '#5d6f80'; cx.fillRect( 14, 12, 36, 34 );
	cx.fillStyle = '#7f93a4'; cx.fillRect( 14, 12, 36, 8 );
	const tex = new THREE.CanvasTexture( cv );
	tex.wrapS = tex.wrapT = THREE.RepeatWrapping; tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 8;
	// The same cell with only the pane lit, switched on after dark.
	const cv2 = document.createElement( 'canvas' ); cv2.width = cv2.height = 64;
	const cx2 = cv2.getContext( '2d' );
	cx2.fillStyle = '#000000'; cx2.fillRect( 0, 0, 64, 64 );
	cx2.fillStyle = '#ffd98a'; cx2.fillRect( 14, 12, 36, 34 );
	const glow = new THREE.CanvasTexture( cv2 );
	glow.wrapS = glow.wrapT = THREE.RepeatWrapping; glow.colorSpace = THREE.SRGBColorSpace;
	wallMat = new THREE.MeshLambertMaterial( { vertexColors: true, map: tex, emissive: 0xffffff, emissiveMap: glow, emissiveIntensity: 0 } );
	const wallMesh = new THREE.Mesh( build( walls, true ), wallMat );
	const roofMesh = new THREE.Mesh( build( roofs, false ), new THREE.MeshLambertMaterial( { vertexColors: true } ) );
	wallMesh.castShadow = wallMesh.receiveShadow = roofMesh.castShadow = roofMesh.receiveShadow = true;
	scene.add( wallMesh, roofMesh );
	const outline = new THREE.LineSegments( mergeGeometries( lines ), new THREE.LineBasicMaterial( { color: 0x2b2f36, transparent: true, opacity: 0.45 } ) );
	scene.add( outline );

}

// ---------- trees ----------
{

	const n = SCENE.trees.length;
	const crown = new THREE.InstancedMesh( new THREE.IcosahedronGeometry( 1, 1 ), new THREE.MeshLambertMaterial( { flatShading: true } ), n );
	const trunk = new THREE.InstancedMesh( new THREE.CylinderGeometry( 0.25, 0.32, 1, 6 ).rotateX( Math.PI / 2 ), new THREE.MeshLambertMaterial( { color: C.trunk } ), n );
	const o = new THREE.Object3D(), col = new THREE.Color();
	SCENE.trees.forEach( ( t, i ) => {

		const r = 2.8 + hash( i ) * 2.4, h = 2.2 + hash( i + 0.5 ) * 2, LAND = ground( t[ 0 ], t[ 1 ] );
		o.rotation.set( 0, 0, hash( i + 0.3 ) * 6.28 );
		o.position.set( t[ 0 ], t[ 1 ], LAND + h + r * 0.75 ); o.scale.set( r, r, r * 1.05 ); o.updateMatrix(); crown.setMatrixAt( i, o.matrix );
		o.position.set( t[ 0 ], t[ 1 ], LAND + h / 2 ); o.scale.set( 1, 1, h + 1 ); o.updateMatrix(); trunk.setMatrixAt( i, o.matrix );
		col.setHSL( 0.26 + hash( i + 0.7 ) * 0.08, 0.36 + hash( i + 0.9 ) * 0.14, 0.27 + hash( i + 0.1 ) * 0.1 ); crown.setColorAt( i, col );

	} );
	crown.castShadow = true; crown.receiveShadow = true;
	scene.add( crown, trunk );

}

// ---------- fountains ----------
const jets = [];
for ( const [ x, y, r ] of SCENE.fountains ) {

	const LAND = ground( x, y );
	const rim = new THREE.Mesh( new THREE.CylinderGeometry( r, r, 1, 40 ).rotateX( Math.PI / 2 ), new THREE.MeshLambertMaterial( { color: 0xcfc7b6 } ) );
	rim.position.set( x, y, LAND + 0.5 );
	const pool = new THREE.Mesh( new THREE.CircleGeometry( r * 0.9, 40 ), new THREE.MeshLambertMaterial( { color: 0x6fb7c4 } ) );
	pool.position.set( x, y, LAND + 1.02 );
	const jh = Math.min( 30, r * 1.4 );
	const jet = new THREE.Mesh( new THREE.ConeGeometry( Math.max( 0.5, r * 0.08 ), jh, 12 ).rotateX( Math.PI / 2 ), new THREE.MeshLambertMaterial( { color: 0xffffff, transparent: true, opacity: 0.85 } ) );
	jet.position.set( x, y, LAND + 1 + jh / 2 );
	jets.push( { jet, h: jh } );
	rim.castShadow = rim.receiveShadow = true;
	scene.add( rim, pool, jet );

}

// ---------- the tied-arch bridges ----------
for ( const a of SCENE.arches ) {

	const A = new THREE.Vector2( ...a.a ), B = new THREE.Vector2( ...a.b );
	const along = B.clone().sub( A ), L = along.length(); along.normalize();
	const across = new THREE.Vector2( - along.y, along.x );
	const rise = L * 0.17, mat = new THREE.MeshLambertMaterial( { color: C.arch } );
	const geoms = [];
	for ( const s of [ - 1, 1 ] ) {

		const off = across.clone().multiplyScalar( s * a.w / 2 );
		const at = t => { const p = A.clone().addScaledVector( along, t * L ).add( off ); return new THREE.Vector3( p.x, p.y, a.z + 4 * rise * t * ( 1 - t ) ); };
		const pts = []; for ( let i = 0; i <= 32; i ++ ) pts.push( at( i / 32 ) );
		geoms.push( new THREE.TubeGeometry( new THREE.CatmullRomCurve3( pts ), 48, 1.3, 6 ) );
		for ( let i = 1; i < 16; i ++ ) {                   // hangers from the arch down to the deck

			const p = at( i / 16 ), h = p.z - a.z;
			geoms.push( new THREE.CylinderGeometry( 0.28, 0.28, h, 5 ).rotateX( Math.PI / 2 ).translate( p.x, p.y, a.z + h / 2 ) );

		}

	}
	for ( let i = 2; i <= 14; i += 2 ) {                    // braces tying the two arches together

		const t = i / 16, c = A.clone().addScaledVector( along, t * L ), z = a.z + 4 * rise * t * ( 1 - t );
		if ( z - a.z < 9 ) continue;
		const g = new THREE.CylinderGeometry( 0.45, 0.45, a.w, 5 );
		g.rotateZ( Math.atan2( across.y, across.x ) - Math.PI / 2 ); g.translate( c.x, c.y, z );
		geoms.push( g );

	}
	const m = new THREE.Mesh( mergeGeometries( geoms.map( g => { const n = g.index ? g.toNonIndexed() : g; n.deleteAttribute( 'uv' ); return n; } ) ), mat );
	m.castShadow = true;
	scene.add( m );

}

// ---------- cars: simple looping motion along drivable roads (not a traffic simulation) ----------
const lanes = [];
for ( const r of SCENE.roads ) {

	if ( ! r.d ) continue;
	const mk = ( pts, off ) => {

		const seg = []; let len = 0;
		for ( let i = 0; i < pts.length - 1; i ++ ) { const l = Math.hypot( pts[ i + 1 ][ 0 ] - pts[ i ][ 0 ], pts[ i + 1 ][ 1 ] - pts[ i ][ 1 ] ); seg.push( l ); len += l; }
		if ( len > 25 ) lanes.push( { pts, seg, len, off, speed: /motorway|trunk/.test( r.k ) ? 19 : 9 } );

	};
	mk( r.p, r.d === 1 ? 0 : r.w / 4 );
	if ( r.d === 2 ) mk( [ ...r.p ].reverse(), r.w / 4 );

}
const total = lanes.reduce( ( s, l ) => s + l.len, 0 );
const CARS = Math.min( 420, Math.round( total / 60 ) );
const CAR_COLORS = [ 0xf2f2f0, 0x2b2d31, 0xb8bcc2, 0x8c2f2a, 0x2f4f7a, 0xd9d9d6, 0x55585e ];
const carMesh = new THREE.InstancedMesh( new THREE.BoxGeometry( 4.4, 1.9, 1.5 ), new THREE.MeshLambertMaterial(), CARS );
carMesh.castShadow = true;
const cars = [];
{

	const col = new THREE.Color();
	for ( let i = 0; i < CARS; i ++ ) {

		let pick = hash( i + 3.3 ) * total, lane = lanes[ 0 ];
		for ( const l of lanes ) { if ( pick < l.len ) { lane = l; break; } pick -= l.len; }
		cars.push( { lane, d: pick, v: lane.speed * ( 0.8 + hash( i + 9 ) * 0.4 ) } );
		carMesh.setColorAt( i, col.set( CAR_COLORS[ i % CAR_COLORS.length ] ) );

	}

}
scene.add( carMesh );
const carObj = new THREE.Object3D();
function moveCars( dt ) {

	for ( let i = 0; i < cars.length; i ++ ) {

		const c = cars[ i ], l = c.lane;
		c.d = ( c.d + c.v * dt ) % l.len;
		let d = c.d, k = 0;
		while ( k < l.seg.length - 1 && d > l.seg[ k ] ) { d -= l.seg[ k ]; k ++; }
		const a = l.pts[ k ], b = l.pts[ k + 1 ], t = l.seg[ k ] ? d / l.seg[ k ] : 0;
		const dx = ( b[ 0 ] - a[ 0 ] ) / ( l.seg[ k ] || 1 ), dy = ( b[ 1 ] - a[ 1 ] ) / ( l.seg[ k ] || 1 );
		carObj.position.set( a[ 0 ] + ( b[ 0 ] - a[ 0 ] ) * t + dy * l.off, a[ 1 ] + ( b[ 1 ] - a[ 1 ] ) * t - dx * l.off, a[ 2 ] + ( b[ 2 ] - a[ 2 ] ) * t + 1.0 );
		carObj.rotation.set( 0, 0, Math.atan2( dy, dx ) );
		carObj.updateMatrix(); carMesh.setMatrixAt( i, carObj.matrix );

	}
	carMesh.instanceMatrix.needsUpdate = true;

}

// ---------- view ----------
const controls = new MapControls( camera, renderer.domElement );
controls.enableDamping = true;
controls.maxPolarAngle = Math.PI * 0.42;
controls.zoomToCursor = true;
controls.minZoom = 0.5; controls.maxZoom = 14;
const POINT = new THREE.Vector3( - 170, - 30, ground( - 170, - 30 ) );     // roughly the middle of Point State Park
function setView( azimuthDeg = 70, pitchDeg = 45, zoom = 1 ) {

	const az = azimuthDeg * Math.PI / 180, p = pitchDeg * Math.PI / 180;
	const f = new THREE.Vector3( Math.sin( az ) * Math.cos( p ), Math.cos( az ) * Math.cos( p ), - Math.sin( p ) );
	controls.target.copy( POINT );
	camera.position.copy( POINT ).addScaledVector( f, - 3000 );
	camera.zoom = zoom; camera.updateProjectionMatrix();
	controls.update();

}
function resize() {

	const w = window.innerWidth, h = window.innerHeight, view = 520;   // metres of height shown at zoom 1
	renderer.setSize( w, h );
	camera.left = - view * w / h / 2; camera.right = view * w / h / 2; camera.top = view / 2; camera.bottom = - view / 2;
	camera.updateProjectionMatrix();

}
window.addEventListener( 'resize', resize );
resize(); setView();

// Time of day: moves the sun and warms or cools the light.
const timeInput = document.getElementById( 'time' ), timeLabel = document.getElementById( 'timeLabel' );
function setTime( hours ) {

	const day = THREE.MathUtils.clamp( Math.sin( ( hours - 6 ) / 12 * Math.PI ), 0, 1 );     // 0 at 6am and 6pm, 1 at noon
	const az = ( hours - 12 ) / 12 * Math.PI + Math.PI;                                       // sun swings east to west through south
	const el = 0.12 + day * 0.95;
	sun.position.copy( mid ).add( new THREE.Vector3( Math.sin( az ) * Math.cos( el ), Math.cos( az ) * Math.cos( el ), Math.sin( el ) ).multiplyScalar( 3000 ) );
	const night = hours < 5.5 || hours > 18.5;
	sun.intensity = night ? 0.5 : 0.9 + day * 1.6;
	sun.color.set( night ? 0x8fa6d8 : 0xffffff ).lerp( new THREE.Color( 0xffb46b ), night ? 0 : 1 - day );
	hemi.intensity = night ? 1.0 : 1.0 + day * 0.7;
	if ( wallMat ) wallMat.emissiveIntensity = night ? 0.85 : 0;
	hemi.color.set( night ? 0x7f93c8 : 0xffffff );
	scene.background.set( night ? 0x232a3d : C.sky );
	const hh = Math.floor( hours ), mm = Math.round( ( hours - hh ) * 60 );
	timeLabel.textContent = `${ ( ( hh + 11 ) % 12 ) + 1 }:${ String( mm ).padStart( 2, '0' ) } ${ hh < 12 ? 'am' : 'pm' }`;

}
timeInput.addEventListener( 'input', () => setTime( parseFloat( timeInput.value ) ) );
setTime( parseFloat( timeInput.value ) );
document.getElementById( 'reset' ).addEventListener( 'click', () => setView() );

let last = performance.now();
function tick( now ) {

	const dt = Math.min( 0.1, ( now - last ) / 1000 ); last = now;
	moveCars( dt );
	for ( const j of jets ) j.jet.scale.z = 0.9 + 0.1 * Math.sin( now / 180 );
	controls.update();
	renderer.render( scene, camera );
	requestAnimationFrame( tick );

}
requestAnimationFrame( tick );
window.__ready = true;
window.__setView = setView;
window.__setTime = h => { timeInput.value = h; setTime( h ); };
