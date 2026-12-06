// Model Tags card (issue #188): loads the tag registry once and shares it with
// the registry editor and the assignment editor. onChanged refetches so the
// server stays the source of truth (spec D10). Mounted in SettingsView.
import { useCallback, useEffect, useState } from 'react';
import { Card } from '../components/ui';
import { useAuth } from '../lib/auth/useAuth';
import { fetchTagRegistry, type TagRegistry } from '../lib/api/modelTags';
import ModelAssignmentEditor from './ModelAssignmentEditor';
import TagRegistryEditor from './TagRegistryEditor';
import styles from './ModelTagsCard.module.css';

const EMPTY: TagRegistry = { tags: [], assignments: {}, config_saved: false };

export default function ModelTagsCard() {
  const { user } = useAuth();
  const isOwner = user?.role === 'owner';

  const [registry, setRegistry] = useState<TagRegistry>(EMPTY);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');

  const load = useCallback(async () => {
    try {
      setRegistry(await fetchTagRegistry());
      setState('ready');
    } catch {
      setState('error');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <Card className={styles.card} header={<strong>Model Tags</strong>}>
      {state === 'loading' && (
        <p className={styles.status} role="status">
          Loading tags…
        </p>
      )}
      {state === 'error' && (
        <p className={styles.errorText} role="alert">
          Couldn’t load model tags.
        </p>
      )}
      {state === 'ready' && (
        <>
          {!isOwner && (
            // Wording kept distinct from the inference card's "Owner privileges
            // required." so neither query can match both (SettingsView test).
            <p className={styles.status}>Editing tags requires owner privileges.</p>
          )}
          <h3 className={styles.sectionHeading}>Tag registry</h3>
          <TagRegistryEditor tags={registry.tags} isOwner={isOwner} onChanged={() => void load()} />
          <h3 className={styles.sectionHeading}>Assign tags to models</h3>
          <ModelAssignmentEditor
            tags={registry.tags}
            assignments={registry.assignments}
            configSaved={registry.config_saved}
            isOwner={isOwner}
            onChanged={() => void load()}
          />
        </>
      )}
    </Card>
  );
}
