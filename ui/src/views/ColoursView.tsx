import { useState } from "react";
import { api } from "../api/client";
import type { Corners, PageRecord, ProfileReport } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { TargetCanvas } from "../components/TargetCanvas";
import { useAction, useLoaded, useRoute, useStored } from "../lib/hooks";
import { sizeOf } from "../lib/pages";
import { plain, when } from "../lib/text";

/** Teaches zxanner what a scanner's colours mean, from a scan of a target whose colours are known. */
export function ColoursView() {
  const [, page] = useRoute();
  const [device] = useStored("device");
  const profiles = useLoaded(device, () => api.profiles(device ?? ""));
  return (
    <>
      <h1>Colours</h1>
      <p className="soft">
        Every scanner sees colours in its own way. With an IT8.7/2 target, a card of 264 patches
        that comes with a file of what each one measures, zxanner learns how yours differs.
      </p>
      <div className="stack">
        {profiles.error ? <ErrorNotice error={profiles.error} /> : null}
        {device && profiles.data ? (
          <Profiles device={device} profiles={profiles.data} onChange={profiles.reload} />
        ) : null}
        {page ? (
          <NewProfile key={page} page={page} onMade={profiles.reload} />
        ) : (
          <section className="card" aria-label="How to make a profile">
            <h2>Making a profile</h2>
            <ol>
              <li>Lay the target on the glass, straight and alone.</li>
              <li>
                <a href="#/scan">Scan it</a> in colour at 200 dpi or more, with every adjustment
                left alone.
              </li>
              <li>
                Open the document and choose <em>Use as a colour target</em>.
              </li>
            </ol>
          </section>
        )}
      </div>
    </>
  );
}

function Profiles({
  device,
  profiles,
  onChange,
}: {
  device: string;
  profiles: ProfileReport[];
  onChange: () => void;
}) {
  const removing = useAction();
  return (
    <section className="card stack" aria-label="Profiles of this scanner">
      <h2>On your scanner</h2>
      {profiles.length ? null : <p>No profile yet. Colours come as the scanner sees them.</p>}
      {profiles.map((profile) => (
        <div key={profile.source} className="stack tight">
          <div className="row">
            <strong>{plain(profile.source)}</strong>
            <span className="small soft">made {when(profile.made)}</span>
            <button
              className="danger"
              disabled={removing.busy}
              onClick={() =>
                void removing.run(async () => {
                  await api.deleteProfile(device, profile.source);
                  onChange();
                })
              }
            >
              Remove
            </button>
          </div>
          <Quality profile={profile} />
        </div>
      ))}
      {removing.error ? <ErrorNotice error={removing.error} /> : null}
      {profiles.length ? (
        <p className="small soft">
          The recipe stage <em>Color profile</em>, part of the recipe <em>Photo color</em>, applies
          it.
        </p>
      ) : null}
    </section>
  );
}

function Quality({ profile }: { profile: ProfileReport }) {
  return (
    <>
      <dl className="figures">
        <div>
          <dt>Without it</dt>
          <dd>{profile.before_mean.toFixed(1)}</dd>
        </div>
        <div>
          <dt>With it</dt>
          <dd>{profile.after_mean.toFixed(1)}</dd>
        </div>
        <div>
          <dt>On colours it has not seen</dt>
          <dd>{profile.held_out_mean.toFixed(1)}</dd>
        </div>
      </dl>
      <p className="small soft">
        The mean difference from the true colours (CIEDE2000). Below 1 nobody can tell; 2 to 3 is
        good for a scanner.
      </p>
    </>
  );
}

function NewProfile({ page, onMade }: { page: string; onMade: () => void }) {
  const record = useLoaded(`page:${page}`, () => api.page(page));
  const [reference, setReference] = useState<{ name: string; text: string } | null>(null);
  const [found, setFound] = useState<{ corners: Corners; likeness: number } | null>(null);
  const [made, setMade] = useState<ProfileReport | null>(null);
  const action = useAction();

  const read = (file: File | undefined) =>
    void action.run(async () => {
      setFound(null);
      setMade(null);
      if (!file) return;
      const next = { name: file.name, text: await file.text() };
      setReference(next);
      setFound(await api.findTarget(page, next.text, null));
    });
  if (record.error) return <ErrorNotice error={record.error} />;
  if (!record.data) return <p>Loading…</p>;
  return (
    <section className="card stack" aria-label="New profile">
      <h2>From this scan</h2>
      <label className="field">
        The file that came with the target
        <input
          type="file"
          accept=".txt,.it8,.cgats,.cie,.q60,text/plain"
          onChange={(e) => read(e.target.files?.[0])}
        />
      </label>
      {action.error ? <ErrorNotice error={action.error} /> : null}
      {action.busy ? <p role="status">Looking closely…</p> : null}
      {found && reference ? (
        <>
          <p>
            The outline should run around the 264 colour patches, with A1 at the first of them. Pull
            a corner if it does not.{" "}
            <span className="soft small">Likeness {(found.likeness * 100).toFixed(0)} %</span>
          </p>
          <TargetCanvas
            page={page}
            size={sizeOf(record.data)}
            corners={found.corners}
            onChange={(corners) => setFound({ ...found, corners })}
          />
          <button
            className="main"
            disabled={action.busy}
            onClick={() =>
              void action.run(async () => {
                setMade(await api.makeProfile(page, reference.text, found.corners));
                onMade();
              })
            }
          >
            Make the profile of this scanner's {sourceOf(record.data)}
          </button>
        </>
      ) : null}
      {made ? (
        <div className="notice" role="status">
          <strong>Done.</strong>
          <Quality profile={made} />
        </div>
      ) : null}
    </section>
  );
}

const sourceOf = (record: PageRecord) => plain(record.request.source).toLowerCase();
