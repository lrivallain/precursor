/**
 * A number per object, the same each time it is asked for that object: a React
 * key that changes when a plugin registers a new component or action under the
 * same id (a fixed build, hot reload), so it gets a fresh error boundary
 * instead of the failed one.
 */

const keys = new WeakMap<object, number>();
let next = 0;

export function identityKey(value: object): number {
  let key = keys.get(value);
  if (key === undefined) keys.set(value, (key = next++));
  return key;
}
