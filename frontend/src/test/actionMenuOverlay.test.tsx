import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ActionMenu } from '../components/ui/ActionMenu'
import {
  computeFloatingPosition,
  isFullyWithinViewport,
} from '../overlays/floatingPosition'

function mockRect(
  element: HTMLElement,
  rect: { x: number; y: number; width: number; height: number },
) {
  vi.spyOn(element, 'getBoundingClientRect').mockReturnValue({
    x: rect.x,
    y: rect.y,
    width: rect.width,
    height: rect.height,
    top: rect.y,
    left: rect.x,
    bottom: rect.y + rect.height,
    right: rect.x + rect.width,
    toJSON() {
      return rect
    },
  } as DOMRect)
}

describe('floating ActionMenu overlay', () => {
  it('computes an above placement near the bottom of the viewport', () => {
    const position = computeFloatingPosition(
      { top: 700, left: 40, width: 36, height: 36, bottom: 736, right: 76 },
      { width: 260, height: 180 },
      { viewport: { width: 800, height: 760 } },
    )
    expect(position.placement).toBe('above')
    expect(position.top + 180).toBeLessThanOrEqual(700)
    expect(
      isFullyWithinViewport(
        {
          top: position.top,
          left: position.left,
          width: 260,
          height: 180,
          bottom: position.top + 180,
          right: position.left + 260,
        },
        { width: 800, height: 760 },
      ),
    ).toBe(true)
  })

  it('opens below when there is room', () => {
    const position = computeFloatingPosition(
      { top: 80, left: 20, width: 36, height: 36, bottom: 116, right: 56 },
      { width: 260, height: 160 },
      { viewport: { width: 800, height: 760 } },
    )
    expect(position.placement).toBe('below')
    expect(position.top).toBeGreaterThanOrEqual(116)
  })

  it('portals the menu outside an overflow-clipped composer', async () => {
    const user = userEvent.setup()
    const onAttach = vi.fn()
    render(
      <div data-testid="composer-card" style={{ overflow: 'hidden', height: 64 }}>
        <ActionMenu
          label="More actions"
          icon="plus"
          items={[
            { id: 'file', label: 'Attach File', icon: 'paperclip', onSelect: onAttach },
            { id: 'photos', label: 'Photos', icon: 'image', onSelect: () => undefined },
            {
              id: 'start',
              label: 'Start New Conversation',
              onSelect: () => undefined,
            },
            {
              id: 'discard',
              label: 'Discard Conversation',
              destructive: true,
              onSelect: () => undefined,
            },
          ]}
        />
      </div>,
    )

    const trigger = screen.getByRole('button', { name: 'More actions' })
    mockRect(trigger, { x: 24, y: 680, width: 36, height: 36 })
    await user.click(trigger)

    const menu = screen.getByRole('menu', { name: 'More actions' })
    expect(menu.parentElement).toBe(document.body)
    expect(screen.getByTestId('composer-card').contains(menu)).toBe(false)
    expect(menu.getAttribute('data-placement')).toBe('above')
    expect(screen.getByRole('menuitem', { name: 'Attach File' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Photos' })).toBeInTheDocument()
    expect(
      screen.getByRole('menuitem', { name: 'Start New Conversation' }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('menuitem', { name: 'Discard Conversation' }),
    ).toBeInTheDocument()
  })
})
