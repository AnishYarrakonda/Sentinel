/* Hands the 3D room to page.js, once everything it needs has arrived. If this file, or the browser's
   3D, doesn't work, the page keeps its flat view, and nothing else changes. */
import {makeStage, loadRoom} from './stage.js';
loadRoom().then(assets => {
  if (!assets) return dispatchEvent(new Event('stage-missing'));
  window.makeStage = (canvas, room) => makeStage(canvas, room, {assets});
  dispatchEvent(new Event('stage-ready'));
}).catch(why => console.warn(why));
