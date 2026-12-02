// The Model map's graph libraries, as one file with no network fetches: Cytoscape.js (with
// the fCoSE layout) for the model and entity views, Sigma.js on graphology (with
// ForceAtlas2) for the whole-organization view. All MIT; see graph.LICENSES.txt.
import cytoscape from "cytoscape";
import fcose from "cytoscape-fcose";
import Graph from "graphology";
import Sigma from "sigma";
import forceAtlas2 from "graphology-layout-forceatlas2";
import { circular, random } from "graphology-layout";

cytoscape.use(fcose);
window.VMGraph = { cytoscape, Graph, Sigma, forceAtlas2, circular, random };
