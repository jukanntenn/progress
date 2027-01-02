import { afterEach, describe, expect, it, vi } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { I18nextProvider } from 'react-i18next'
import i18n from '@/i18n'
import { ConnectionTestDialog } from './ConnectionTestDialog'

const OK = {
  target: 'Vite',
  url: 'https://raw.githubusercontent.com/vitejs/vite/CHANGELOG.md',
  ok: true,
  status_code: 200,
  elapsed_ms: 312,
  error: null,
}
const FAILED = {
  target: 'Miniflux',
  url: 'https://reader.example.com',
  ok: false,
  status_code: null,
  elapsed_ms: 15003,
  error: 'timed out after 15s',
}

function renderDialog(results: Array<typeof OK | typeof FAILED>) {
  const onOpenChange = vi.fn()
  render(
    <I18nextProvider i18n={i18n}>
      <ConnectionTestDialog open onOpenChange={onOpenChange} results={results} />
    </I18nextProvider>,
  )
  return { onOpenChange }
}

afterEach(() => {
  i18n.changeLanguage('en')
})

describe('ConnectionTestDialog', () => {
  it('summarises an all-green run', () => {
    renderDialog([OK])
    expect(screen.getByRole('status')).toHaveTextContent('All connections succeeded')
  })

  it('counts failures and shows each target with its outcome', () => {
    renderDialog([OK, FAILED])
    expect(screen.getByRole('status')).toHaveTextContent('1 of 2 connections failed')

    const [okItem, failedItem] = within(
      screen.getByRole('list', { name: 'Connection results' }),
    ).getAllByRole('listitem')
    expect(okItem).toHaveTextContent('Vite')
    expect(okItem).toHaveTextContent('HTTP 200')
    expect(okItem).toHaveTextContent('312 ms')
    expect(okItem).toHaveTextContent('https://raw.githubusercontent.com/vitejs/vite/CHANGELOG.md')
    expect(okItem).not.toHaveTextContent('timed out')

    expect(failedItem).toHaveTextContent('Miniflux')
    expect(failedItem).toHaveTextContent('timed out after 15s')
    expect(failedItem).not.toHaveTextContent('HTTP')
  })

  it('closes through the Close button', async () => {
    const { onOpenChange } = renderDialog([OK])
    const footerClose = screen.getAllByRole('button', { name: 'Close' }).slice(-1)[0]
    expect(footerClose).toBeDefined()
    await userEvent.setup().click(footerClose as HTMLElement)
    expect(onOpenChange.mock.calls[0]?.[0]).toBe(false)
  })

  it('renders the Chinese catalog', async () => {
    await i18n.changeLanguage('zh-Hans')
    renderDialog([OK, FAILED])
    expect(screen.getByRole('status')).toHaveTextContent('1 / 2 个连接失败')
    expect(screen.getByRole('dialog', { name: '连接测试' })).toBeInTheDocument()
  })
})
