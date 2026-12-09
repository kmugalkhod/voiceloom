// The inset strip under the top bar: worker offline, model downloading, or low disk (DESIGN.md "WorkerBanner").

import { engineName, type HealthState } from '../api/useHealth'
import { Icon } from './Icon'

export interface WorkerBannerProps extends HealthState {
  /** Model being downloaded, if the caller knows it better than health does. */
  model?: string | null
  /** Download progress 0–100, when known. */
  progress?: number | null
  /** VOICELOOM_MIN_FREE_GB, 2 GB by default. */
  minFreeGb?: number
}

export function WorkerBanner({ health, unreachable, checked, model, progress, minFreeGb = 2 }: WorkerBannerProps) {
  if (!checked) return null

  if (unreachable || !health || !health.worker.alive) {
    return (
      <div className="banner banner-offline" role="alert" data-banner="offline">
        <Icon name="cloud-off" />
        <p>
          <strong>The worker isn’t running.</strong> New jobs wait in the queue and start when it’s back. Stop
          Voiceloom with Ctrl+C and run <code>./start.sh</code> again.
        </p>
      </div>
    )
  }

  if (health.worker.state === 'downloading') {
    const name = model ?? engineName(health.loaded_engine) ?? 'the model'
    return (
      <div className="banner banner-download" role="status" data-banner="downloading">
        <Icon name="download" />
        <p>
          <strong>Downloading {name}… this happens once.</strong> The model is saved on this Mac, so later runs
          work offline. Your sentences start as soon as it’s ready.
        </p>
        <div
          className="meter"
          role="progressbar"
          aria-label="Model download"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={progress ?? undefined}
        >
          {progress != null && <span style={{ width: `${progress}%` }} />}
        </div>
      </div>
    )
  }

  if (health.disk_low) {
    return (
      <div className="banner banner-warn" role="status" data-banner="low-disk">
        <Icon name="alert" />
        <p>
          <strong>{health.disk_free_gb.toFixed(1)} GB free on this disk.</strong> Voiceloom needs at least{' '}
          {minFreeGb} GB to keep generating. Delete old narrations in History to make room.
        </p>
      </div>
    )
  }

  return null
}
