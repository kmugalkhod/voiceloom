// Placeholder: T-20 builds the Studio (script editor, voice picker, live segment list).

import { useParams } from 'react-router-dom'

export function StudioPage() {
  const { id } = useParams()
  return (
    <div className="page-head">
      <h1>{id ? 'Narration' : 'New narration'}</h1>
    </div>
  )
}
