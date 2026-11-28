from __future__ import annotations

from .ats import AshbySource, GreenhouseSource, LeverSource, SmartRecruitersSource
from .experimental import GlassdoorSource, UnsupportedSource, WellfoundSource
from .hiringcafe import HiringCafeSource
from .indeed import IndeedSource
from .instahyre import InstahyreSource
from .linkedin import LinkedInSource
from .naukri import NaukriSource
from .portals import (
    ICIMSSource,
    JazzHRSource,
    JobviteSource,
    RecruiteeSource,
    WorkableSource,
    WorkdaySource,
)
from .remote_boards import (
    HimalayasSource,
    JobicySource,
    RemoteOKSource,
    RemotiveSource,
    WeWorkRemotelySource,
)


def build_sources(cfg, limit: int | None = None):
    sources_cfg = cfg.section("sources")

    def enabled(key: str) -> bool:
        return bool((sources_cfg.get(key) or {}).get("enabled", False))

    sources = []

    if enabled("greenhouse"):
        sources.append(GreenhouseSource(cfg, limit))
    if enabled("lever"):
        sources.append(LeverSource(cfg, limit))
    if enabled("ashby"):
        sources.append(AshbySource(cfg, limit))
    if enabled("smartrecruiters"):
        sources.append(SmartRecruitersSource(cfg, limit))
    if enabled("workday"):
        sources.append(WorkdaySource(cfg, limit))
    if enabled("workable"):
        sources.append(WorkableSource(cfg, limit))
    if enabled("recruitee"):
        sources.append(RecruiteeSource(cfg, limit))
    if enabled("jazzhr"):
        sources.append(JazzHRSource(cfg, limit))
    if enabled("jobvite"):
        sources.append(JobviteSource(cfg, limit))
    if enabled("icims"):
        sources.append(ICIMSSource(cfg, limit))
    if enabled("linkedin"):
        sources.append(LinkedInSource(cfg, limit))
    if enabled("naukri"):
        sources.append(NaukriSource(cfg, limit))
    if enabled("indeed"):
        sources.append(IndeedSource(cfg, limit))
    if enabled("glassdoor"):
        sources.append(GlassdoorSource(cfg, limit))
    if enabled("wellfound"):
        sources.append(WellfoundSource(cfg, limit))
    if enabled("instahyre"):
        sources.append(InstahyreSource(cfg, limit))
    if enabled("remoteok"):
        sources.append(RemoteOKSource(cfg, limit))
    if enabled("remotive"):
        sources.append(RemotiveSource(cfg, limit))
    if enabled("jobicy"):
        sources.append(JobicySource(cfg, limit))
    if enabled("himalayas"):
        sources.append(HimalayasSource(cfg, limit))
    if enabled("hiringcafe"):
        sources.append(HiringCafeSource(cfg, limit))
    if enabled("weworkremotely"):
        sources.append(WeWorkRemotelySource(cfg, limit))
    if enabled("cutshort"):
        note = (sources_cfg.get("cutshort") or {}).get("note") or "Cutshort requires an account."
        sources.append(UnsupportedSource(cfg, "cutshort", note, limit))

    return sources
