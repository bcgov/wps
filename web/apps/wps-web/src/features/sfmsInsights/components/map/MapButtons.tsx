import AddIcon from '@mui/icons-material/Add'
import FullscreenIcon from '@mui/icons-material/Fullscreen'
import FullscreenExitIcon from '@mui/icons-material/FullscreenExit'
import RemoveIcon from '@mui/icons-material/Remove'
import { Box, IconButton, Tooltip } from '@mui/material'
import { styled } from '@mui/material/styles'
import type { Map as OlMap } from 'ol'
import { FullScreen } from 'ol/control'
import { type RefObject, useEffect, useRef, useState } from 'react'

const ZOOM_DURATION_MS = 250

// Only descendants of the full screen element are displayed, so tooltips can't be portalled to the document body.
const TOOLTIP_SLOT_PROPS = { popper: { disablePortal: true } }

const ButtonContainer = styled(Box)({
  position: 'absolute',
  bottom: '1rem',
  left: '1rem',
  display: 'flex',
  alignItems: 'center',
  gap: '9px',
  zIndex: 1000
})

const MapButton = styled(IconButton)({
  width: '31px',
  height: '31px',
  padding: 0,
  backgroundColor: 'white',
  border: '1px solid #c4c4c4',
  borderRadius: '5px',
  color: '#222222',
  '&:hover': {
    backgroundColor: '#f0f0f0'
  }
})

const LargeMapButton = styled(MapButton)(({ theme }) => ({
  width: '35px',
  height: '35px',
  boxShadow: theme.shadows[3],
  color: theme.palette.primary.main
}))

interface MapButtonsProps {
  map: OlMap | null
  /** The non-openlayers element to display while in full screen full screen. */
  fullScreenSourceRef: RefObject<HTMLElement | null>
}

const MapButtons = ({ map, fullScreenSourceRef }: MapButtonsProps) => {
  const [isFullScreen, setIsFullScreen] = useState<boolean>(false)
  const controlTargetRef = useRef<HTMLDivElement | null>(null)
  const fullScreenLabel = isFullScreen ? 'Exit full screen' : 'Full screen'

  useEffect(() => {
    if (!map || !fullScreenSourceRef.current) {
      return
    }
    // There is no public method for toggling OpenLayers full screen mode, you have to use the library's button
    // The FullScreen control renders its own button, so give it a detached target and trigger it from our custom button.
    const target = document.createElement('div')
    const control = new FullScreen({
      source: fullScreenSourceRef.current,
      target
    })
    control.on('enterfullscreen', () => setIsFullScreen(true))
    control.on('leavefullscreen', () => setIsFullScreen(false))
    map.addControl(control)
    controlTargetRef.current = target

    return () => {
      map.removeControl(control)
      controlTargetRef.current = null
    }
  }, [map, fullScreenSourceRef])

  const toggleFullScreen = () => {
    // OpenLayers has no public method to toggle full screen, so click the FullScreencontrol's button.
    controlTargetRef.current?.querySelector('button')?.click()
  }

  const zoomBy = (delta: number) => {
    const view = map?.getView()
    const currentZoom = view?.getZoom()
    if (!view || currentZoom === undefined) {
      return
    }
    const zoom = view.getConstrainedZoom(currentZoom + delta)
    if (view.getAnimating()) {
      view.cancelAnimations()
    }
    view.animate({ zoom, duration: ZOOM_DURATION_MS })
  }

  return (
    <ButtonContainer>
      <Tooltip title={fullScreenLabel} placement="top" slotProps={TOOLTIP_SLOT_PROPS}>
        <LargeMapButton aria-label={fullScreenLabel} onClick={toggleFullScreen}>
          {isFullScreen ? (
            <FullscreenExitIcon sx={{ fontSize: '22px' }} />
          ) : (
            <FullscreenIcon sx={{ fontSize: '22px' }} />
          )}
        </LargeMapButton>
      </Tooltip>
      <Tooltip title="Zoom in" placement="top" slotProps={TOOLTIP_SLOT_PROPS}>
        <MapButton aria-label="Zoom in" onClick={() => zoomBy(1)}>
          <AddIcon sx={{ fontSize: '18px' }} />
        </MapButton>
      </Tooltip>
      <Tooltip title="Zoom out" placement="top" slotProps={TOOLTIP_SLOT_PROPS}>
        <MapButton aria-label="Zoom out" onClick={() => zoomBy(-1)}>
          <RemoveIcon sx={{ fontSize: '18px' }} />
        </MapButton>
      </Tooltip>
    </ButtonContainer>
  )
}

export default MapButtons
