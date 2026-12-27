// Long computations written once, as generators that stop at every `yield`. The page runs
// them in short slices, so it can scroll, answer clicks and repaint in between; tests and
// short inputs run them straight through. Both give the same result: only the caller's
// pauses differ. (A web worker cannot do this work: browsers have no DOMParser there.)

export type Steps<T> = Generator<void, T, void>;

/** Points handled between two possible pauses; checking the clock at every one would cost time. */
export const BATCH = 256;

/** Longest run before a pause, milliseconds. A single step that takes longer is not cut. */
const SLICE_MS = 30;

/** Without a pause, in one go. */
export function runNow<T>(steps: Steps<T>): T {
  for (;;) {
    const { done, value } = steps.next();
    if (done) return value;
  }
}

/** In slices, giving the page a turn after each one. An error in a step rejects the promise. */
export async function runInSlices<T>(steps: Steps<T>, pause: () => Promise<void> = nextTurn): Promise<T> {
  let started = performance.now();
  for (;;) {
    const { done, value } = steps.next();
    if (done) return value;
    if (performance.now() - started >= SLICE_MS) {
      await pause();
      started = performance.now();
    }
  }
}

/** The page's next turn. Timers would do, but browsers slow them to one a second in a hidden tab. */
function nextTurn(): Promise<void> {
  return new Promise(resolve => {
    const { port1, port2 } = new MessageChannel();
    port1.onmessage = () => { port1.close(); resolve(); };
    port2.postMessage(null);
  });
}

/** Resolves once the page has had time to show its latest state. */
export function shown(): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, 50));
}
