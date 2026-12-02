import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import SourceLink from './SourceLink'

it('links the displayed release to its corresponding public source tag', () => {
  render(<SourceLink version="1.1.0-gregorin.1" />)
  expect(screen.getByRole('link', { name: 'Source code · 1.1.0-gregorin.1' }))
    .toHaveAttribute('href', 'https://github.com/agregorin/ourschool/tree/v1.1.0-gregorin.1')
})

it('does not invent a release tag for an unversioned development build', () => {
  render(<SourceLink version="dev" />)
  expect(screen.getByRole('link', { name: 'Source code (development build)' }))
    .toHaveAttribute('href', 'https://github.com/agregorin/ourschool')
})
