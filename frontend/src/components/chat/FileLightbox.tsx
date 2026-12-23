// One ledger item, opened large: image fit or native PDF frame, plus
// save/remove. Shared by the LedgerStrip and the transcript's attachment
// history so both surfaces stay byte-identical readers.

import { XIcon } from '../ui/icons';
import { fileUrl } from '../../lib/api/files';
import styles from './FileLightbox.module.css';

export interface LightboxFile {
  id: string;
  filename: string;
  mime: string;
}

interface Props {
  file: LightboxFile;
  onClose: () => void;
  /** When set, a remove affordance appears (ledger strip). */
  onRemove?: () => void;
}

export default function FileLightbox({ file, onClose, onRemove }: Props) {
  return (
    <div className={styles.lightbox} role="dialog" aria-label={file.filename} onClick={onClose}>
      <div className={styles.frame} onClick={(e) => e.stopPropagation()}>
        <div className={styles.lbHead}>
          <span>{file.filename}</span>
          <span className={styles.lbActions}>
            <a href={fileUrl(file.id)} download={file.filename}>
              save ↓
            </a>{' '}
            {onRemove && (
              <button type="button" title="Remove from the ledger" onClick={onRemove}>
                remove
              </button>
            )}{' '}
            <button type="button" onClick={onClose} aria-label="Close">
              <XIcon />
            </button>
          </span>
        </div>
        {file.mime.startsWith('image/') ? (
          <img src={fileUrl(file.id)} alt={file.filename} className={styles.lbImage} />
        ) : (
          <iframe src={fileUrl(file.id)} title={file.filename} className={styles.lbPdf} />
        )}
      </div>
    </div>
  );
}
