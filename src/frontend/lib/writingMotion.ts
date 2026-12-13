// How the pen of the writing scene moves, in the picture's own pixels: three short lines of
// handwriting, a pause, the ink fades and it starts again.

const NIB = { x: 626, y: 603 }; // where the nib is in the still picture
const SAMPLE_MS = 1000 / 60;
const WRITE_SPEED = 0.021; // pixels of line per millisecond
const RETURN_MS = 520;
const HOLD_MS = 1400;
const FADE_MS = 600;
const LETTER = 4.2; // width of one handwritten letter
const WORD_GAP = 5;
const LIFT = 3.5; // how high the pen is raised between words and lines
// Each line: where it starts, then the widths of its words.
const LINES = [
  { x: 586, row: 0, words: [17, 13, 25] },
  { x: 588, row: 1, words: [26, 9, 20] },
  { x: 586, row: 2, words: [12, 30] },
];

interface Sample {
  x: number;
  y: number;
  down: boolean;
}

// The ruled lines of the page rise a little towards the right.
const baseline = (row: number, x: number) => 0.04 * x + 580.5 + row * 9;

const ease = (t: number) => t * t * (3 - 2 * t);

// The shapes of the letters: how high each reaches, how far it loops back (negative) or leans, and
// whether it is an arch. The same letters come every time.
const LETTERS = [
  { height: 4.6, swing: 1.2, arch: false },
  { height: 4.2, swing: 0.3, arch: true },
  { height: 8.8, swing: -1.7, arch: false },
  { height: 5.2, swing: -1.1, arch: false },
  { height: 3.6, swing: 0.8, arch: true },
];
const letterShape = (row: number, letter: number) => LETTERS[(letter * letter + 3 * letter + row * 2) % LETTERS.length];

function travel(samples: Sample[], to: { x: number; y: number }, ms: number) {
  const from = samples[samples.length - 1];
  const steps = Math.max(1, Math.round(ms / SAMPLE_MS));
  for (let i = 1; i <= steps; i += 1) {
    const t = ease(i / steps);
    samples.push({
      x: from.x + (to.x - from.x) * t,
      y: from.y + (to.y - from.y) * t - LIFT * Math.sin((Math.PI * i) / steps),
      down: false,
    });
  }
}

function writeWord(samples: Sample[], row: number, left: number, width: number, firstLetter: number) {
  const steps = Math.round(width / WRITE_SPEED / SAMPLE_MS);
  for (let i = 0; i <= steps; i += 1) {
    const along = (width * i) / steps;
    const phase = (2 * Math.PI * along) / LETTER;
    const { height, swing, arch } = letterShape(row, firstLetter + Math.floor(along / LETTER));
    const rise = arch ? Math.abs(Math.sin(phase / 2)) : (1 - Math.cos(phase)) / 2;
    samples.push({
      x: left + along + swing * Math.sin(phase),
      y: baseline(row, left + along) - height * rise,
      down: true,
    });
  }
}

function writePage(): Sample[] {
  const start = { x: LINES[0].x, y: baseline(0, LINES[0].x) };
  const samples: Sample[] = [{ ...start, down: false }];
  for (const line of LINES) {
    let left = line.x;
    let letters = 0;
    for (const width of line.words) {
      travel(samples, { x: left, y: baseline(line.row, left) }, left === line.x ? RETURN_MS : 180);
      writeWord(samples, line.row, left, width, letters);
      left += width + WORD_GAP;
      letters += Math.ceil(width / LETTER);
    }
  }
  return samples;
}

const SAMPLES = writePage();
const START = SAMPLES[0];
const END = SAMPLES[SAMPLES.length - 1];
const WRITING_MS = (SAMPLES.length - 1) * SAMPLE_MS;
export const WRITING_CYCLE_MS = WRITING_MS + HOLD_MS + FADE_MS + RETURN_MS;

function inkUpTo(last: number): string {
  let path = "";
  for (let i = 1; i <= last; i += 1) {
    const { x, y, down } = SAMPLES[i];
    if (down) path += `${SAMPLES[i - 1].down ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`;
  }
  return path;
}

// Where the hand is moved to and what is written, `elapsed` milliseconds after the start.
export function writingPose(elapsed: number): { dx: number; dy: number; ink: string; opacity: number } {
  const time = elapsed % WRITING_CYCLE_MS;
  const index = Math.min(SAMPLES.length - 1, Math.floor(time / SAMPLE_MS));
  const after = time - WRITING_MS;
  let { x, y } = SAMPLES[index];
  let opacity = 1;
  if (after > 0) {
    opacity = Math.max(0, 1 - Math.max(0, after - HOLD_MS) / FADE_MS);
    const back = Math.min(1, Math.max(0, after - HOLD_MS - FADE_MS) / RETURN_MS);
    x = END.x + (START.x - END.x) * ease(back);
    y = END.y + (START.y - END.y) * ease(back) - LIFT * Math.sin(Math.PI * back);
  }
  return {
    dx: Math.round((x - NIB.x) * 100) / 100,
    dy: Math.round((y - NIB.y) * 100) / 100,
    ink: inkUpTo(index),
    opacity,
  };
}
