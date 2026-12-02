import { config } from '../config/env'

const sourceRepository = 'https://github.com/agregorin/ourschool'

export default function SourceLink({ version = config.app.version }: { version?: string }) {
  // Only a release build can claim a tag-specific corresponding source link.
  const release = /^\d+\.\d+\.\d+-gregorin\.[1-9]\d*$/.test(version)
  const href = release ? `${sourceRepository}/tree/v${version}` : sourceRepository
  return <a className="text-xs text-muted underline hover:text-ink" href={href}>
    Source code {release ? `· ${version}` : '(development build)'}
  </a>
}
