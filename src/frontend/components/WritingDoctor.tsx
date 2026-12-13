import clip from "../assets/writing-clip.webm";
import still from "../assets/writing-desk.webp";

// The doctor writing at the desk, a short silent loop made by aiWork/reading/make_clip.py.
// Decorative, the message says the rest. It plays also where the system asks for less motion.
export function WritingDoctor() {
  return (
    <video
      className="writing-doctor"
      src={clip}
      poster={still}
      width={1232}
      height={754}
      autoPlay
      loop
      muted
      playsInline
      disablePictureInPicture
      aria-hidden="true"
      tabIndex={-1}
    />
  );
}
