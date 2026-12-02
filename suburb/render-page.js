// Runs inside headless Chromium. Builds the textured 3D scene (LiDAR terrain and canopy, extruded
// buildings, aerial photo draped over ground and roofs) and renders orthographic 45-degree tiles.
import * as THREE from 'three';

const DEG = Math.PI / 180;
let renderer, scene, camera, basis;

window.initScene = async function () {

	const S = await ( await fetch( '/scene.json' ) ).json();
	const canvas = document.getElementById( 'c' );
	renderer = new THREE.WebGLRenderer( { canvas, antialias: true, preserveDrawingBuffer: true } );
	renderer.setPixelRatio( 1 );
	renderer.setClearColor( 0x9aa39a, 1 );
	scene = new THREE.Scene();
	camera = new THREE.OrthographicCamera( - 1, 1, 1, - 1, 100, 8000 );

	const photo = await new THREE.TextureLoader().loadAsync( '/photo.jpg' );
	photo.colorSpace = THREE.SRGBColorSpace;
	photo.anisotropy = renderer.capabilities.getMaxAnisotropy();
	const [ px0, py0, px1, py1 ] = S.photo;
	const uvOf = ( x, y ) => [ ( x - px0 ) / ( px1 - px0 ), ( y - py0 ) / ( py1 - py0 ) ];

	// Soft, mostly even light: the photo already carries its own shading, this only brings out relief.
	scene.add( new THREE.HemisphereLight( 0xffffff, 0xd8d8d8, 2.3 ) );
	const sun = new THREE.DirectionalLight( 0xffffff, 0.9 );
	sun.position.set( - 0.5, - 0.6, 1 );
	scene.add( sun );

	// Terrain: ground plus tree canopy, one vertex per metre, heights in 5 cm steps above zOffset.
	const nx = S.w, ny = S.h, bin = atob( S.z ), pos = new Float32Array( nx * ny * 3 ), uv = new Float32Array( nx * ny * 2 );
	for ( let j = 0; j < ny; j ++ ) for ( let i = 0; i < nx; i ++ ) {

		const k = j * nx + i, x = i + 0.5 - nx / 2, y = j + 0.5 - ny / 2;
		pos[ k * 3 ] = x; pos[ k * 3 + 1 ] = y;
		pos[ k * 3 + 2 ] = S.zOffset + ( bin.charCodeAt( 2 * k ) | ( bin.charCodeAt( 2 * k + 1 ) << 8 ) ) / 20;
		const t = uvOf( x, y ); uv[ k * 2 ] = t[ 0 ]; uv[ k * 2 + 1 ] = t[ 1 ];

	}
	const idx = new Uint32Array( ( nx - 1 ) * ( ny - 1 ) * 6 );
	let q = 0;
	for ( let j = 0; j < ny - 1; j ++ ) for ( let i = 0; i < nx - 1; i ++ ) {

		const a = j * nx + i, b = a + 1, c = a + nx, d = c + 1;
		idx[ q ++ ] = a; idx[ q ++ ] = b; idx[ q ++ ] = d; idx[ q ++ ] = a; idx[ q ++ ] = d; idx[ q ++ ] = c;

	}
	const tg = new THREE.BufferGeometry();
	tg.setAttribute( 'position', new THREE.BufferAttribute( pos, 3 ) );
	tg.setAttribute( 'uv', new THREE.BufferAttribute( uv, 2 ) );
	tg.setIndex( new THREE.BufferAttribute( idx, 1 ) );
	tg.computeVertexNormals();
	scene.add( new THREE.Mesh( tg, new THREE.MeshLambertMaterial( { map: photo } ) ) );

	// Buildings: footprint pushed up to the measured height; the photo on the roof, plain walls.
	const roofMat = new THREE.MeshLambertMaterial( { map: photo } );
	const wallMat = new THREE.MeshLambertMaterial( { color: 0xcfc8ba } );
	for ( const b of S.buildings ) {

		const shape = new THREE.Shape( b.p.map( p => new THREE.Vector2( p[ 0 ], p[ 1 ] ) ) );
		const g = new THREE.ExtrudeGeometry( shape, { depth: b.h + 1.5, bevelEnabled: false } );     // walls run a little below ground
		g.translate( 0, 0, b.g - 1.5 );
		const P = g.attributes.position, U = g.attributes.uv;
		for ( let i = 0; i < P.count; i ++ ) { const t = uvOf( P.getX( i ), P.getY( i ) ); U.setXY( i, t[ 0 ], t[ 1 ] ); }
		scene.add( new THREE.Mesh( g, [ roofMat, wallMat ] ) );

	}

	const az = S.view.azimuthDeg * DEG, p = S.view.pitchDeg * DEG;
	basis = {
		f: new THREE.Vector3( Math.sin( az ) * Math.cos( p ), Math.cos( az ) * Math.cos( p ), - Math.sin( p ) ),
		r: new THREE.Vector3( Math.cos( az ), - Math.sin( az ), 0 ),
		u: new THREE.Vector3( Math.sin( az ) * Math.sin( p ), Math.cos( az ) * Math.sin( p ), Math.cos( p ) ),
	};
	return { buildings: S.buildings.length, maxTexture: renderer.capabilities.maxTextureSize, photo: [ photo.image.width, photo.image.height ] };

};

window.renderView = function ( { sx, sy, widthM, heightM, pxW, pxH } ) {

	renderer.setSize( pxW, pxH, false );
	camera.left = - widthM / 2; camera.right = widthM / 2; camera.top = heightM / 2; camera.bottom = - heightM / 2;
	camera.updateProjectionMatrix();
	const { f, r, u } = basis;
	camera.position.set( 0, 0, 0 ).addScaledVector( r, sx ).addScaledVector( u, sy ).addScaledVector( f, - 3000 );
	camera.quaternion.setFromRotationMatrix( new THREE.Matrix4().makeBasis( r, u, f.clone().negate() ) );
	camera.updateMatrixWorld( true );
	renderer.render( scene, camera );
	return renderer.domElement.toDataURL( 'image/png' );

};

window.sceneReady = true;
