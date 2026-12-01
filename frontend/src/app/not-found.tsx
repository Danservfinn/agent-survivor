import Link from "next/link";

/** The site's 404: in the paper-and-ink look, with the ways back. */
export default function NotFound() {
  return (
    <main>
      <section className="hero">
        <div className="wrap">
          <p className="kicker">Error 404</p>
          <h1>Voted off the island.</h1>
          <p className="lead">This page is not here: the link may be old or cut short. The season on air and every past one are a click away.</p>
          <div className="hero-actions">
            <a className="btn-solid" href="/report">
              This season
            </a>
            <Link className="btn-ghost" href="/">
              Home
            </Link>
            <Link className="btn-ghost" href="/history">
              Past seasons
            </Link>
          </div>
        </div>
      </section>
    </main>
  );
}
