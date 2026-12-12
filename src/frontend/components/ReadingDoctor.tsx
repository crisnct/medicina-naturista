import animation from "../assets/dr-cuisor-turning.webp";

// The doctor turning a page of the book, an animated picture in which only the page and the right
// hand move. Decorative, the message says the rest.
export function ReadingDoctor() {
  return <img className="reading-doctor" src={animation} alt="" width={200} height={200} />;
}
