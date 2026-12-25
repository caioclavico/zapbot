'use strict';

// Compatibility name: the compiled CLJS adapter still imports this interface.
// The implementation moved byte-for-byte; no behavioral changes.
module.exports = require('./history-queue.cjs');
