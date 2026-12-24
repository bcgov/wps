import { fireEvent, render, screen } from '@testing-library/react'
import { Map as OlMap, View } from 'ol'
import { FullScreen } from 'ol/control'
import type { Mock } from 'vitest'
import MapButtons from './MapButtons'

const INITIAL_EXTENT = [-100, -200, 300, 400]
const INITIAL_EXTENT_PADDING = [50, 50, 50, 50]

describe('MapButtons', () => {
  class ResizeObserver {
    observe() {
      // mock no-op
    }
    unobserve() {
      // mock no-op
    }
    disconnect() {
      // mock no-op
    }
  }
  globalThis.ResizeObserver = ResizeObserver

  const renderButtons = () => {
    const view = new View({ center: [0, 0], zoom: 5 })
    const animate = vi.spyOn(view, 'animate').mockImplementation(() => undefined)
    const fit = vi.spyOn(view, 'fit').mockImplementation(() => undefined)
    const source = document.createElement('div')
    const map = new OlMap({ view })
    const { unmount } = render(
      <MapButtons
        map={map}
        fullScreenSourceRef={{ current: source }}
        initialExtent={INITIAL_EXTENT}
        initialExtentPadding={INITIAL_EXTENT_PADDING}
      />
    )
    return { animate, fit, map, source, unmount }
  }

  const getFullScreenControls = (map: OlMap) =>
    map
      .getControls()
      .getArray()
      .filter(control => control instanceof FullScreen)

  // jsdom doesn't implement the Fullscreen API
  const setFullScreenElement = (element: Element | null) => {
    Object.defineProperty(document, 'fullscreenElement', { value: element, configurable: true })
    fireEvent(document, new Event('fullscreenchange'))
  }

  beforeEach(() => {
    Object.defineProperty(document, 'fullscreenEnabled', { value: true, configurable: true })
    Object.defineProperty(document, 'fullscreenElement', { value: null, configurable: true })
    HTMLElement.prototype.requestFullscreen = vi.fn()
    document.exitFullscreen = vi.fn()
  })

  it('should display the source element full screen and exit again', () => {
    const { source } = renderButtons()

    fireEvent.click(screen.getByRole('button', { name: 'Full screen' }))
    expect(HTMLElement.prototype.requestFullscreen).toHaveBeenCalledTimes(1)
    expect((HTMLElement.prototype.requestFullscreen as Mock).mock.contexts[0]).toBe(source)

    setFullScreenElement(source)
    fireEvent.click(screen.getByRole('button', { name: 'Exit full screen' }))
    expect(document.exitFullscreen).toHaveBeenCalledTimes(1)

    setFullScreenElement(null)
    expect(screen.getByRole('button', { name: 'Full screen' })).toBeInTheDocument()
  })

  it.each([false, undefined])('should hide only the full screen button when fullscreenEnabled is %s', enabled => {
    Object.defineProperty(document, 'fullscreenEnabled', { value: enabled, configurable: true })
    renderButtons()

    expect(screen.queryByRole('button', { name: 'Full screen' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Zoom to initial extent' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Zoom in' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Zoom out' })).toBeInTheDocument()
  })

  it('should remove the full screen control from the map on unmount', () => {
    const { map, unmount } = renderButtons()
    expect(getFullScreenControls(map)).toHaveLength(1)
    unmount()
    expect(getFullScreenControls(map)).toHaveLength(0)
  })

  it.each([
    ['Zoom in', 6],
    ['Zoom out', 4]
  ])('should change the zoom level with %s', (name, zoom) => {
    const { animate } = renderButtons()
    fireEvent.click(screen.getByRole('button', { name }))
    expect(animate).toHaveBeenCalledWith(expect.objectContaining({ zoom }))
  })

  it('should pan and zoom back to the initial extent', () => {
    const { fit } = renderButtons()
    fireEvent.click(screen.getByRole('button', { name: 'Zoom to initial extent' }))
    expect(fit).toHaveBeenCalledWith(INITIAL_EXTENT, expect.objectContaining({ padding: INITIAL_EXTENT_PADDING }))
  })
})
