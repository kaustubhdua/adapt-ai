// A status word ("Thinking", "Working") with a soft light passing across it while something runs.
// Plain CSS animation; speed 0 or reduced motion shows the word still.
export default function Shimmer({ text, speed = 3 }) {
  return (
    <span className={speed ? 'shimmer' : 'shimmer still'} style={speed ? { animationDuration: `${speed}s` } : undefined}>
      {text}
    </span>
  )
}
