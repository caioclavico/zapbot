'use strict';

function stateOf(egg) {
  return String(egg.state ?? egg.estado ?? '').toLowerCase();
}

function countField(value, fallback) {
  if (value == null || value === '') return fallback;
  const n = Number(value);
  return Number.isSafeInteger(n) && n >= 0 ? n : fallback;
}

function inventoryEggs(data) {
  return (Array.isArray(data?.eggs) ? data.eggs : [])
    .filter((egg) => egg && typeof egg === 'object');
}

function availableEggs(data) {
  return inventoryEggs(data).filter((egg) => stateOf(egg) === 'inventory');
}

function summarizeEggInventory(data) {
  const all = inventoryEggs(data);
  const available = [];
  const other = [];
  let incubating = 0;
  let ready = 0;
  let deliveryPending = 0;
  for (const egg of all) {
    switch (stateOf(egg)) {
      case 'inventory': available.push(egg); break;
      case 'hatched': break;
      case 'incubating': incubating += 1; other.push(egg); break;
      case 'ready-to-hatch': ready += 1; other.push(egg); break;
      case 'delivery-pending': deliveryPending += 1; other.push(egg); break;
      default: other.push(egg);
    }
  }
  const detailed = available.length + other.length;
  const occupied = Math.max(detailed, countField(data?.inventarioCount ?? data?.['inventario-count'], detailed));
  const capacity = countField(data?.limiteInventario ?? data?.['limite-inventario'], 9) || 9;
  const queued = countField(data?.pendingEggGrants ?? data?.['pending-egg-grants'], 0);
  return { available, other, occupied, capacity, queued, incubating, ready, deliveryPending,
    withoutDetails: occupied - (available.length + incubating + ready + deliveryPending) };
}

module.exports = { availableEggs, stateOf, summarizeEggInventory };
