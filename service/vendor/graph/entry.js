// The Model map's graph libraries, as one file with no network fetches: Cytoscape.js (with
// the fCoSE layout) for the model and entity views, three.js for the galaxy (every entity
// as a planet, in 2D and 3D). All MIT; see graph.LICENSES.txt.
import cytoscape from "cytoscape";
import fcose from "cytoscape-fcose";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { MapControls } from "three/examples/jsm/controls/MapControls.js";

cytoscape.use(fcose);
window.VMGraph = { cytoscape, THREE, MapControls, OrbitControls };
