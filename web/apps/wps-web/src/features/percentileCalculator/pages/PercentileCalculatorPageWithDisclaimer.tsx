import InfoIcon from '@mui/icons-material/Info'
import { Button, Dialog, DialogActions, DialogContent, DialogTitle } from '@mui/material'
import PercentileCalculatorPage from 'features/percentileCalculator/pages/PercentileCalculatorPage'
import React from 'react'

interface Props {
  showDisclaimer: boolean
}

const PercentileCalculatorPageWithDisclaimer: React.FunctionComponent<Props> = (props: Props) => {
  const [show, setShow] = React.useState(props.showDisclaimer)

  const handleClose = () => {
    setShow(false)
  }

  if (!show) {
    return <PercentileCalculatorPage />
  }

  return (
    <Dialog
      open
      aria-labelledby="warranty-disclaimer-title"
      aria-describedby="warranty-disclaimer-description"
      slotProps={{ paper: { autoFocus: true, tabIndex: -1, sx: { maxWidth: 800, m: 2 } } }}
    >
      <DialogTitle id="warranty-disclaimer-title" sx={{ textAlign: 'center' }}>
        <InfoIcon color="secondary" fontSize="large" sx={{ display: 'block', mx: 'auto', mb: 1 }} />
        Warranty Disclaimer
      </DialogTitle>
      <DialogContent dividers>
        <p id="warranty-disclaimer-description">
          This 90th Percentile Forest Fire Weather Index (FWI) system software and related documentation is provided as
          a public service by the Government of British Columbia, Box 9411, Victoria, British Columbia, Canada V8W 9V1.
        </p>
        <p>
          This 90th Percentile Forest Fire Weather Index (FWI) system software and related documentation are provided
          &quot;as is&quot; without warranty of any kind, whether express or implied. Users of this software and
          documentation do so at their own risk. All implied warranties, including, without limitation, implied
          warranties of merchantability, fitness for a particular purpose, and non-infringement, are hereby expressly
          disclaimed. Links and references to any other websites or software are provided for information only and
          listing shall not be taken as endorsement of any kind.
        </p>
        <p>
          The Government of British Columbia is not responsible for the content or reliability of any linked software
          and websites and does not endorse the content, products, services or views expressed within them. It is the
          responsibility of all persons who use 90th Percentile Forest Fire Weather Index (FWI) system software and
          related documentation to independently confirm the accuracy of the data, information, or results obtained
          through their use.
        </p>
        <p>
          Limitation of Liabilities Under no circumstances will the Government of British Columbia be liable to any
          person or business entity for any direct, indirect, special, incidental, consequential, or other damages based
          on any use of this software and documentation or any other software to which this site is linked, including,
          without limitation, any lost profits, business interruption, or loss of programs or information, even if the
          Government of British Columbia has been specifically advised of the possibility of such damages.
        </p>
      </DialogContent>
      <DialogActions sx={{ justifyContent: 'center' }}>
        <Button
          id="disclaimer-accept-button"
          data-testid="disclaimer-accept-button"
          variant="contained"
          onClick={handleClose}
        >
          Accept
        </Button>
      </DialogActions>
    </Dialog>
  )
}

export default React.memo(PercentileCalculatorPageWithDisclaimer)
