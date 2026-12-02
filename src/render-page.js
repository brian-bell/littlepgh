// Runs inside headless Chromium. Loads Google's Photorealistic 3D Tiles and
// renders orthographic 45-degree views (colour + depth) on request.
import * as THREE from 'three';
import { TilesRenderer, WGS84_ELLIPSOID } from '3d-tiles-renderer';
import { GoogleCloudAuthPlugin, GLTFExtensionsPlugin, TileCompressionPlugin } from '3d-tiles-renderer/plugins';
import { DRACOLoader } from 'three/examples/jsm/loaders/DRACOLoader.js';

const DEG = Math.PI / 180;
let renderer, scene, camera, tiles, cfg, basis;
const errors = [];

window.initScene = async function ( config, apiToken ) {

	cfg = config;
	const canvas = document.getElementById( 'c' );
	renderer = new THREE.WebGLRenderer( { canvas, antialias: true, preserveDrawingBuffer: true } );
	renderer.setPixelRatio( 1 );
	renderer.setClearColor( 0x6f8f9f, 1 );

	scene = new THREE.Scene();
	camera = new THREE.OrthographicCamera( - 1, 1, 1, - 1, cfg.near, cfg.far );

	tiles = new TilesRenderer();
	tiles.registerPlugin( new GoogleCloudAuthPlugin( { apiToken, autoRefreshToken: true } ) );
	tiles.registerPlugin( new TileCompressionPlugin() );
	const draco = new DRACOLoader().setDecoderPath( '/draco/' );
	tiles.registerPlugin( new GLTFExtensionsPlugin( { dracoLoader: draco } ) );
	tiles.errorTarget = cfg.errorTarget;
	tiles.lruCache.minSize = 3000;
	tiles.lruCache.maxSize = 6000;
	tiles.addEventListener( 'load-error', e => errors.push( String( e.error && e.error.message || e.error ) ) );
	// Flat, unlit shading: the redraw step supplies its own light.
	tiles.addEventListener( 'load-model', ( { scene: s } ) => {

		s.traverse( o => {

			if ( o.isMesh && ! o.material.isMeshBasicMaterial ) {

				o.material = new THREE.MeshBasicMaterial( { map: o.material.map } );

			}

		} );

	} );

	// Put the scene in a local east-north-up frame at the origin so X=east, Y=north, Z=up.
	const enu = new THREE.Matrix4();
	WGS84_ELLIPSOID.getEastNorthUpFrame( cfg.origin.lat * DEG, cfg.origin.lon * DEG, cfg.origin.height, enu );
	tiles.group.matrixAutoUpdate = false;
	tiles.group.matrix.copy( enu ).invert();
	tiles.group.updateMatrixWorld( true );
	scene.add( tiles.group );

	const az = cfg.view.azimuthDeg * DEG, p = cfg.view.pitchDeg * DEG;
	basis = {
		f: new THREE.Vector3( Math.sin( az ) * Math.cos( p ), Math.cos( az ) * Math.cos( p ), - Math.sin( p ) ),
		r: new THREE.Vector3( Math.cos( az ), - Math.sin( az ), 0 ),
		u: new THREE.Vector3( Math.sin( az ) * Math.sin( p ), Math.cos( az ) * Math.sin( p ), Math.cos( p ) ),
	};

	tiles.setCamera( camera );
	return true;

};

function placeCamera( sx, sy, widthM, heightM, pxW, pxH ) {

	renderer.setSize( pxW, pxH, false );
	camera.left = - widthM / 2; camera.right = widthM / 2;
	camera.top = heightM / 2; camera.bottom = - heightM / 2;
	camera.near = cfg.near; camera.far = cfg.far;
	camera.updateProjectionMatrix();
	const { f, r, u } = basis;
	camera.position.set( 0, 0, 0 )
		.addScaledVector( r, sx ).addScaledVector( u, sy ).addScaledVector( f, - cfg.cameraDistance );
	const m = new THREE.Matrix4().makeBasis( r, u, f.clone().negate() );
	camera.quaternion.setFromRotationMatrix( m );
	camera.updateMatrixWorld( true );
	tiles.setResolutionFromRenderer( camera, renderer );

}

const frame = () => new Promise( res => requestAnimationFrame( res ) );

// Keep updating until nothing is downloading or parsing for a run of frames.
async function settle( timeoutMs ) {

	const t0 = performance.now();
	let quiet = 0;
	while ( performance.now() - t0 < timeoutMs ) {

		tiles.update();
		renderer.render( scene, camera );
		const s = tiles.stats;
		const busy = s.downloading + s.parsing + ( s.queued || 0 );
		quiet = ( busy === 0 && tiles.root ) ? quiet + 1 : 0;
		if ( quiet > 40 ) return true;
		await frame();

	}
	return false;

}

const depthMaterial = new THREE.ShaderMaterial( {
	uniforms: { near: { value: 1 }, far: { value: 2 } },
	vertexShader: 'varying float vD; void main(){ vec4 mv = modelViewMatrix * vec4(position,1.0); vD = -mv.z; gl_Position = projectionMatrix * mv; }',
	// 24-bit distance from the camera plane packed into RGB.
	fragmentShader: `varying float vD; uniform float near; uniform float far;
		void main(){ float d = clamp((vD-near)/(far-near),0.0,1.0) * 16777215.0;
		float r = floor(d/65536.0); float g = floor((d-r*65536.0)/256.0); float b = floor(d-r*65536.0-g*256.0);
		gl_FragColor = vec4(r/255.0,g/255.0,b/255.0,1.0); }`,
} );

window.renderView = async function ( { sx, sy, widthM, heightM, pxW, pxH, depth = false, timeoutMs = 240000 } ) {

	placeCamera( sx, sy, widthM, heightM, pxW, pxH );
	const settled = await settle( timeoutMs );
	renderer.render( scene, camera );
	const out = { settled, stats: { ...tiles.stats }, visible: tiles.visibleTiles.size, errors: errors.splice( 0 ).slice( 0, 5 ) };
	out.color = renderer.domElement.toDataURL( 'image/png' );
	if ( depth ) {

		depthMaterial.uniforms.near.value = cfg.near;
		depthMaterial.uniforms.far.value = cfg.far;
		const bg = renderer.getClearColor( new THREE.Color() ).clone();
		renderer.setClearColor( 0xffffff, 1 );
		scene.overrideMaterial = depthMaterial;
		renderer.render( scene, camera );
		out.depth = renderer.domElement.toDataURL( 'image/png' );
		scene.overrideMaterial = null;
		renderer.setClearColor( bg, 1 );

	}
	return out;

};

window.sceneReady = true;
