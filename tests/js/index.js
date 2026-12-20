// Entry point so that `node --test tests/js/` works: Node resolves a directory
// argument to its index.js. Works whether the package is CommonJS or ESM.
// Add new *.test.mjs files here.
import('./indicators.test.mjs');
import('./transforms.test.mjs');
import('./options-math.test.mjs');
import('./backtest.test.mjs');
import('./script.test.mjs');
import('./analysis.test.mjs');
import('./feed.test.mjs');
import('./paper-math.test.mjs');
import('./events.test.mjs');
import('./replay.test.mjs');
