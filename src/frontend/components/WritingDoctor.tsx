import { useEffect, useRef } from "react";
import desk from "../assets/writing-desk.webp";
import hand from "../assets/writing-hand.webp";
import { writingPose } from "../lib/writingMotion";

// The doctor writing at the desk: the hand moves over the still picture and the ink appears under
// the pen. Decorative, the message says the rest.
export function WritingDoctor() {
  const ink = useRef<SVGPathElement>(null);
  const pen = useRef<SVGGElement>(null);
  // It runs also where the system asks for less motion: the hand moves a few pixels, and a still
  // picture would look broken.
  useEffect(() => {
    let start: number | null = null;
    let frame = window.requestAnimationFrame(function draw(now) {
      start ??= now;
      const pose = writingPose(now - start);
      ink.current?.setAttribute("d", pose.ink);
      ink.current?.setAttribute("opacity", String(pose.opacity));
      pen.current?.setAttribute("transform", `translate(${pose.dx} ${pose.dy})`);
      frame = window.requestAnimationFrame(draw);
    });
    return () => window.cancelAnimationFrame(frame);
  }, []);
  return (
    <svg className="writing-doctor" viewBox="0 0 1344 756" aria-hidden="true" focusable="false">
      <image href={desk} width={1344} height={756} />
      <path ref={ink} className="writing-ink" />
      <g ref={pen}>
        {/* The hand's place in the still picture, from aiWork/reading/make_desk.py. */}
        <image href={hand} x={440} y={480} width={191} height={130} />
      </g>
    </svg>
  );
}
