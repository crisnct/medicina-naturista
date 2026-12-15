import { tr } from "../lib/texts";
import doctorPortrait from "../assets/dr-cuisor.webp";

export function DoctorAvatar() {
  return (
    <span className="doctor-avatar">
      <img src={doctorPortrait} alt={tr("interface.assistant_avatar_alt")} width={40} height={40} />
    </span>
  );
}
