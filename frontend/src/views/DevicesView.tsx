// Devices page — opened from the Appendix's "Devices & pairing" row. A
// thin shell around DevicesCard (pairing flow + host downloads).
import { useNavigate } from '@tanstack/react-router';
import DevicesCard from './DevicesCard';
import styles from './AppendixView.module.css';

export default function DevicesView() {
  const navigate = useNavigate();
  return (
    <div className={styles.page}>
      <header className={styles.masthead}>
        <button
          type="button"
          className={styles.linkish}
          onClick={() => void navigate({ to: '/apx' })}
        >
          ← appendix
        </button>
      </header>
      <h1 className={styles.h1}>Devices &amp; pairing</h1>
      <p className={styles.sub}>
        mint a code on this page, run it on the other machine — it dials back in.
      </p>
      <section className={styles.section}>
        <DevicesCard />
      </section>
    </div>
  );
}
