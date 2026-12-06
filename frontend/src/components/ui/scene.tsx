/** Background behind the glass: slow-moving soft shapes that the glass frosts. Pure CSS, no images. */

export function Scene() {
  return (
    <div className="scene" aria-hidden="true">
      <span className="blob blob-a" />
      <span className="blob blob-b" />
      <span className="blob blob-c" />
    </div>
  );
}
