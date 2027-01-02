/* Hands the 3D room to page.js. If this file, or the browser's 3D, doesn't work, the page keeps its
   flat view, and nothing else changes. */
import {makeStage} from './stage.js';
window.makeStage = makeStage;
dispatchEvent(new Event('stage-ready'));
