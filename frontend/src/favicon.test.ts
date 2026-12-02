import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { expect, it } from 'vitest'

it('references a valid local SVG favicon that Vite can include in the build', () => {
  const html = new DOMParser().parseFromString(readFileSync(resolve('index.html'), 'utf8'), 'text/html')
  const icon = html.querySelector<HTMLLinkElement>('link[rel="icon"]')
  expect(icon?.getAttribute('type')).toBe('image/svg+xml')
  const href = icon?.getAttribute('href')
  expect(href).toMatch(/^\/[\w.-]+\.svg$/)

  const svg = readFileSync(resolve('public', href!.slice(1)), 'utf8')
  const document = new DOMParser().parseFromString(svg, 'image/svg+xml')
  expect(document.querySelector('parsererror')).toBeNull()
  expect(document.documentElement.tagName).toBe('svg')
})
