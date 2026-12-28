// Populate the sidebar
//
// This is a script, and not included directly in the page, to control the total size of the book.
// The TOC contains an entry for each page, so if each page includes a copy of the TOC,
// the total size of the page becomes O(n**2).
class MDBookSidebarScrollbox extends HTMLElement {
    constructor() {
        super();
    }
    connectedCallback() {
        this.innerHTML = '<ol class="chapter"><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="index.html"><strong aria-hidden="true">1.</strong> Introduction</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="configuration/overview.html"><strong aria-hidden="true">2.</strong> Pipeline Configuration</a></span><ol class="section"><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="configuration/connectors.html"><strong aria-hidden="true">2.1.</strong> Connectors</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="configuration/pipeline_storage.html"><strong aria-hidden="true">2.2.</strong> Pipeline Storage and Revision Control</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="configuration/sources.html"><strong aria-hidden="true">2.3.</strong> Data Sources &amp; Routing</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="configuration/parsers.html"><strong aria-hidden="true">2.4.</strong> Data Parsers</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="configuration/pipeline_dag.html"><strong aria-hidden="true">2.5.</strong> Pipeline (Steps)</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="configuration/models.html"><strong aria-hidden="true">2.6.</strong> Models</a></span></li></ol><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="studio/overview.html"><strong aria-hidden="true">3.</strong> Studio</a></span><ol class="section"><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="studio/dashboard-builder.html"><strong aria-hidden="true">3.1.</strong> Dashboard Builder</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="studio/linked-analytics.html"><strong aria-hidden="true">3.2.</strong> Linked analytics</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="studio/process-intelligence.html"><strong aria-hidden="true">3.3.</strong> Process intelligence</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="studio/causal-investigations.html"><strong aria-hidden="true">3.4.</strong> Causal investigations</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="studio/scenario-lab.html"><strong aria-hidden="true">3.5.</strong> Scenario Lab</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="studio/optimization.html"><strong aria-hidden="true">3.6.</strong> Optimization Studio</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="studio/decision-learning.html"><strong aria-hidden="true">3.7.</strong> Decision Learning</a></span></li></ol><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="science/amarth/index.html"><strong aria-hidden="true">4.</strong> Amarth scientific investigations</a></span><ol class="section"><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="science/amarth/references.html"><strong aria-hidden="true">4.1.</strong> Research and reproducibility</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="science/amarth/discovery.html"><strong aria-hidden="true">4.2.</strong> Discovery and environments</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="science/amarth/latent.html"><strong aria-hidden="true">4.3.</strong> Latent structure and measurement</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="science/amarth/identification.html"><strong aria-hidden="true">4.4.</strong> Identification</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="science/amarth/estimation.html"><strong aria-hidden="true">4.5.</strong> Estimation</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="science/amarth/qualification.html"><strong aria-hidden="true">4.6.</strong> Qualification</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="science/amarth/cooperation.html"><strong aria-hidden="true">4.7.</strong> Cooperation between scientific engines</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="science/amarth/cooperation-protocol.html"><strong aria-hidden="true">4.8.</strong> Paired evaluation of cooperation</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="science/amarth/split-allocation.html"><strong aria-hidden="true">4.9.</strong> Allocation in split registers</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="science/amarth/ledger/index.html"><strong aria-hidden="true">4.10.</strong> Historical evidence</a></span></li></ol><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="operations/telemetry.html"><strong aria-hidden="true">5.</strong> Operations</a></span><ol class="section"><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="operations/observability_contracts.html"><strong aria-hidden="true">5.1.</strong> Observability Contracts</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="operations/intake_dashboard.html"><strong aria-hidden="true">5.2.</strong> Intake delivery in Grafana</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="operations/observability_instrumentation.html"><strong aria-hidden="true">5.3.</strong> Performance and Incident Diagnostics</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="operations/proxies.html"><strong aria-hidden="true">5.4.</strong> API Proxies</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="operations/enterprise_sso.html"><strong aria-hidden="true">5.5.</strong> Enterprise SSO</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="operations/kubernetes.html"><strong aria-hidden="true">5.6.</strong> Kubernetes and k3s</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="operations/utils_email.html"><strong aria-hidden="true">5.7.</strong> Utils Email Accounts</a></span></li></ol><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/overview.html"><strong aria-hidden="true">6.</strong> Internal Architecture</a></span><ol class="section"><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/authorization.html"><strong aria-hidden="true">6.1.</strong> Authorization and Tenant Isolation</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/enterprise_sso.html"><strong aria-hidden="true">6.2.</strong> Enterprise Authentication</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/zero_trust.html"><strong aria-hidden="true">6.3.</strong> Proxy Trust Boundary</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/chatbot.html"><strong aria-hidden="true">6.4.</strong> Chatbot Runtime</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/pengolo_execution.html"><strong aria-hidden="true">6.5.</strong> Pengolo Execution and Memory</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/legal_instruction.html"><strong aria-hidden="true">6.6.</strong> Scoped Legal Instruction</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="operations/mcp.html"><strong aria-hidden="true">6.7.</strong> Authenticated MCP Hub</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="operations/law_mcp_quality.html"><strong aria-hidden="true">6.8.</strong> Law and MCP Quality Evidence</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/chatgpt_plan.html"><strong aria-hidden="true">6.9.</strong> Optional ChatGPT Plan Connection</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/isolated_execution.html"><strong aria-hidden="true">6.10.</strong> Isolated execution</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/document_compiler.html"><strong aria-hidden="true">6.11.</strong> Document Compilation</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/document_signatures.html"><strong aria-hidden="true">6.12.</strong> Document Signatures</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/embedding-profiles.html"><strong aria-hidden="true">6.13.</strong> Embedding Profiles</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/library_retrieval.html"><strong aria-hidden="true">6.14.</strong> Document Retrieval and ESKG</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/retrieval_audit.html"><strong aria-hidden="true">6.15.</strong> Retrieval Audit and Projection Contracts</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/capabilities.html"><strong aria-hidden="true">6.16.</strong> Capability Catalog and Tool Extensions</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/official_plugins.html"><strong aria-hidden="true">6.17.</strong> Official Plugin Runtime</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/plugin_extensibility.html"><strong aria-hidden="true">6.18.</strong> Plugin Extensibility Boundary</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/plugin-installation.html"><strong aria-hidden="true">6.19.</strong> Plugin Installation and Recovery</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/plugin-instances.html"><strong aria-hidden="true">6.20.</strong> Plugin Application Data</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/plugin-migrations.html"><strong aria-hidden="true">6.21.</strong> Linked Instance Migrations</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol-instance-authorization.html"><strong aria-hidden="true">6.22.</strong> GOL Instance Authorization</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/plugin-vault.html"><strong aria-hidden="true">6.23.</strong> Plugin Vault</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/plugin-documents.html"><strong aria-hidden="true">6.24.</strong> Private Plugin Documents</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/pipeline_routing.html"><strong aria-hidden="true">6.25.</strong> Native Pipeline Branch Routing</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol-registry.html"><strong aria-hidden="true">6.26.</strong> GOL Registry Lifecycle</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol.html"><strong aria-hidden="true">6.27.</strong> GOL Canonical Model</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol-knowledge.html"><strong aria-hidden="true">6.28.</strong> Certified Plugin Knowledge</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol_grammar.html"><strong aria-hidden="true">6.29.</strong> GOL Source Grammar</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol_semantics.html"><strong aria-hidden="true">6.30.</strong> GOL Semantic Analysis</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol_security.html"><strong aria-hidden="true">6.31.</strong> GOL Security Contracts</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol_ifc.html"><strong aria-hidden="true">6.32.</strong> Contextual IFC and Verus</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol_archive.html"><strong aria-hidden="true">6.33.</strong> GOLC Local Archives</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol_remote.html"><strong aria-hidden="true">6.34.</strong> Remote GOLC Publication and Reads</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol_export.html"><strong aria-hidden="true">6.35.</strong> Authorized GOL JSON Contracts</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol-dashboard.html"><strong aria-hidden="true">6.36.</strong> GOL Dashboard and Public API</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/linked-analytics.html"><strong aria-hidden="true">6.37.</strong> Analytical execution</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol-validation.html"><strong aria-hidden="true">6.38.</strong> GOL Runtime Invariant Validation</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol-runtime-effects.html"><strong aria-hidden="true">6.39.</strong> GOL Worker Effect Boundary</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/gol-command-invariants.html"><strong aria-hidden="true">6.40.</strong> GOL Command Invariants</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/workspace_authoring.html"><strong aria-hidden="true">6.41.</strong> Pipeline and Ontology Workspaces</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/plugin-ontologies.html"><strong aria-hidden="true">6.42.</strong> Plugin Ontologies</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/mutation-consistency.html"><strong aria-hidden="true">6.43.</strong> Mutation Consistency</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eskg.html"><strong aria-hidden="true">6.44.</strong> ESKG Graph Contract</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eskg-v2.html"><strong aria-hidden="true">6.45.</strong> ESKG v2 integration</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eskg-research/plan.html"><strong aria-hidden="true">6.46.</strong> ESKG Knowledge Engine</a></span><ol class="section"><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eskg-research/audit.html"><strong aria-hidden="true">6.46.1.</strong> Source audit</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eskg-research/ontology.html"><strong aria-hidden="true">6.46.2.</strong> Ontology and contracts</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eskg-research/provenance.html"><strong aria-hidden="true">6.46.3.</strong> Provenance and time</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eskg-research/incremental.html"><strong aria-hidden="true">6.46.4.</strong> Incremental maintenance</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eskg-research/persistence.html"><strong aria-hidden="true">6.46.5.</strong> Storage comparison</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eskg-research/benchmarks.html"><strong aria-hidden="true">6.46.6.</strong> Benchmark matrix</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eskg-research/reviews.html"><strong aria-hidden="true">6.46.7.</strong> Specification reviews</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eskg-research/consumers.html"><strong aria-hidden="true">6.46.8.</strong> Consumer contracts</a></span></li></ol><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/ingestion_contracts.html"><strong aria-hidden="true">6.47.</strong> Published ingestion contracts</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/secure_uploads.html"><strong aria-hidden="true">6.48.</strong> File admission and recovery</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/intake_service.html"><strong aria-hidden="true">6.49.</strong> Intake Service</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/vision_service.html"><strong aria-hidden="true">6.50.</strong> Vision Service</a></span><ol class="section"><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/vision_rust_worker.html"><strong aria-hidden="true">6.50.1.</strong> Vision Rust service</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/vision_benchmark.html"><strong aria-hidden="true">6.50.2.</strong> Vision Rust qualification and performance</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/galadril_plugin_api.html"><strong aria-hidden="true">6.50.3.</strong> Galadril Plugin API</a></span></li></ol><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/data_sinks.html"><strong aria-hidden="true">6.51.</strong> Data Sinks</a></span></li><li class="chapter-item expanded "><span class="chapter-link-wrapper"><a href="architecture/eru.html"><strong aria-hidden="true">6.52.</strong> Eru</a></span></li></ol></li></ol>';
        // Set the current, active page, and reveal it if it's hidden
        let current_page = document.location.href.toString().split('#')[0].split('?')[0];
        if (current_page.endsWith('/')) {
            current_page += 'index.html';
        }
        const links = Array.prototype.slice.call(this.querySelectorAll('a'));
        const l = links.length;
        for (let i = 0; i < l; ++i) {
            const link = links[i];
            const href = link.getAttribute('href');
            if (href && !href.startsWith('#') && !/^(?:[a-z+]+:)?\/\//.test(href)) {
                link.href = path_to_root + href;
            }
            // The 'index' page is supposed to alias the first chapter in the book.
            // Check both with and without the '.html' suffix to be robust against pretty URLs
            if (link.href.replace(/\.html$/, '') === current_page.replace(/\.html$/, '')
                || i === 0
                && path_to_root === ''
                && current_page.endsWith('/index.html')) {
                link.classList.add('active');
                let parent = link.parentElement;
                while (parent) {
                    if (parent.tagName === 'LI' && parent.classList.contains('chapter-item')) {
                        parent.classList.add('expanded');
                    }
                    parent = parent.parentElement;
                }
            }
        }
        // Track and set sidebar scroll position
        this.addEventListener('click', e => {
            if (e.target.tagName === 'A') {
                const clientRect = e.target.getBoundingClientRect();
                const sidebarRect = this.getBoundingClientRect();
                sessionStorage.setItem('sidebar-scroll-offset', clientRect.top - sidebarRect.top);
            }
        }, { passive: true });
        const sidebarScrollOffset = sessionStorage.getItem('sidebar-scroll-offset');
        sessionStorage.removeItem('sidebar-scroll-offset');
        if (sidebarScrollOffset !== null) {
            // preserve sidebar scroll position when navigating via links within sidebar
            const activeSection = this.querySelector('.active');
            if (activeSection) {
                const clientRect = activeSection.getBoundingClientRect();
                const sidebarRect = this.getBoundingClientRect();
                const currentOffset = clientRect.top - sidebarRect.top;
                this.scrollTop += currentOffset - parseFloat(sidebarScrollOffset);
            }
        } else {
            // scroll sidebar to current active section when navigating via
            // 'next/previous chapter' buttons
            const activeSection = document.querySelector('#mdbook-sidebar .active');
            if (activeSection) {
                activeSection.scrollIntoView({ block: 'center' });
            }
        }
        // Toggle buttons
        const sidebarAnchorToggles = document.querySelectorAll('.chapter-fold-toggle');
        function toggleSection(ev) {
            ev.currentTarget.parentElement.parentElement.classList.toggle('expanded');
        }
        Array.from(sidebarAnchorToggles).forEach(el => {
            el.addEventListener('click', toggleSection);
        });
    }
}
window.customElements.define('mdbook-sidebar-scrollbox', MDBookSidebarScrollbox);


// ---------------------------------------------------------------------------
// Support for dynamically adding headers to the sidebar.

(function() {
    // This is used to detect which direction the page has scrolled since the
    // last scroll event.
    let lastKnownScrollPosition = 0;
    // This is the threshold in px from the top of the screen where it will
    // consider a header the "current" header when scrolling down.
    const defaultDownThreshold = 150;
    // Same as defaultDownThreshold, except when scrolling up.
    const defaultUpThreshold = 300;
    // The threshold is a virtual horizontal line on the screen where it
    // considers the "current" header to be above the line. The threshold is
    // modified dynamically to handle headers that are near the bottom of the
    // screen, and to slightly offset the behavior when scrolling up vs down.
    let threshold = defaultDownThreshold;
    // This is used to disable updates while scrolling. This is needed when
    // clicking the header in the sidebar, which triggers a scroll event. It
    // is somewhat finicky to detect when the scroll has finished, so this
    // uses a relatively dumb system of disabling scroll updates for a short
    // time after the click.
    let disableScroll = false;
    // Array of header elements on the page.
    let headers;
    // Array of li elements that are initially collapsed headers in the sidebar.
    // I'm not sure why eslint seems to have a false positive here.
    // eslint-disable-next-line prefer-const
    let headerToggles = [];
    // This is a debugging tool for the threshold which you can enable in the console.
    let thresholdDebug = false;

    // Updates the threshold based on the scroll position.
    function updateThreshold() {
        const scrollTop = window.pageYOffset || document.documentElement.scrollTop;
        const windowHeight = window.innerHeight;
        const documentHeight = document.documentElement.scrollHeight;

        // The number of pixels below the viewport, at most documentHeight.
        // This is used to push the threshold down to the bottom of the page
        // as the user scrolls towards the bottom.
        const pixelsBelow = Math.max(0, documentHeight - (scrollTop + windowHeight));
        // The number of pixels above the viewport, at least defaultDownThreshold.
        // Similar to pixelsBelow, this is used to push the threshold back towards
        // the top when reaching the top of the page.
        const pixelsAbove = Math.max(0, defaultDownThreshold - scrollTop);
        // How much the threshold should be offset once it gets close to the
        // bottom of the page.
        const bottomAdd = Math.max(0, windowHeight - pixelsBelow - defaultDownThreshold);
        let adjustedBottomAdd = bottomAdd;

        // Adjusts bottomAdd for a small document. The calculation above
        // assumes the document is at least twice the windowheight in size. If
        // it is less than that, then bottomAdd needs to be shrunk
        // proportional to the difference in size.
        if (documentHeight < windowHeight * 2) {
            const maxPixelsBelow = documentHeight - windowHeight;
            const t = 1 - pixelsBelow / Math.max(1, maxPixelsBelow);
            const clamp = Math.max(0, Math.min(1, t));
            adjustedBottomAdd *= clamp;
        }

        let scrollingDown = true;
        if (scrollTop < lastKnownScrollPosition) {
            scrollingDown = false;
        }

        if (scrollingDown) {
            // When scrolling down, move the threshold up towards the default
            // downwards threshold position. If near the bottom of the page,
            // adjustedBottomAdd will offset the threshold towards the bottom
            // of the page.
            const amountScrolledDown = scrollTop - lastKnownScrollPosition;
            const adjustedDefault = defaultDownThreshold + adjustedBottomAdd;
            threshold = Math.max(adjustedDefault, threshold - amountScrolledDown);
        } else {
            // When scrolling up, move the threshold down towards the default
            // upwards threshold position. If near the bottom of the page,
            // quickly transition the threshold back up where it normally
            // belongs.
            const amountScrolledUp = lastKnownScrollPosition - scrollTop;
            const adjustedDefault = defaultUpThreshold - pixelsAbove
                + Math.max(0, adjustedBottomAdd - defaultDownThreshold);
            threshold = Math.min(adjustedDefault, threshold + amountScrolledUp);
        }

        if (documentHeight <= windowHeight) {
            threshold = 0;
        }

        if (thresholdDebug) {
            const id = 'mdbook-threshold-debug-data';
            let data = document.getElementById(id);
            if (data === null) {
                data = document.createElement('div');
                data.id = id;
                data.style.cssText = `
                    position: fixed;
                    top: 50px;
                    right: 10px;
                    background-color: 0xeeeeee;
                    z-index: 9999;
                    pointer-events: none;
                `;
                document.body.appendChild(data);
            }
            data.innerHTML = `
                <table>
                  <tr><td>documentHeight</td><td>${documentHeight.toFixed(1)}</td></tr>
                  <tr><td>windowHeight</td><td>${windowHeight.toFixed(1)}</td></tr>
                  <tr><td>scrollTop</td><td>${scrollTop.toFixed(1)}</td></tr>
                  <tr><td>pixelsAbove</td><td>${pixelsAbove.toFixed(1)}</td></tr>
                  <tr><td>pixelsBelow</td><td>${pixelsBelow.toFixed(1)}</td></tr>
                  <tr><td>bottomAdd</td><td>${bottomAdd.toFixed(1)}</td></tr>
                  <tr><td>adjustedBottomAdd</td><td>${adjustedBottomAdd.toFixed(1)}</td></tr>
                  <tr><td>scrollingDown</td><td>${scrollingDown}</td></tr>
                  <tr><td>threshold</td><td>${threshold.toFixed(1)}</td></tr>
                </table>
            `;
            drawDebugLine();
        }

        lastKnownScrollPosition = scrollTop;
    }

    function drawDebugLine() {
        if (!document.body) {
            return;
        }
        const id = 'mdbook-threshold-debug-line';
        const existingLine = document.getElementById(id);
        if (existingLine) {
            existingLine.remove();
        }
        const line = document.createElement('div');
        line.id = id;
        line.style.cssText = `
            position: fixed;
            top: ${threshold}px;
            left: 0;
            width: 100vw;
            height: 2px;
            background-color: red;
            z-index: 9999;
            pointer-events: none;
        `;
        document.body.appendChild(line);
    }

    function mdbookEnableThresholdDebug() {
        thresholdDebug = true;
        updateThreshold();
        drawDebugLine();
    }

    window.mdbookEnableThresholdDebug = mdbookEnableThresholdDebug;

    // Updates which headers in the sidebar should be expanded. If the current
    // header is inside a collapsed group, then it, and all its parents should
    // be expanded.
    function updateHeaderExpanded(currentA) {
        // Add expanded to all header-item li ancestors.
        let current = currentA.parentElement;
        while (current) {
            if (current.tagName === 'LI' && current.classList.contains('header-item')) {
                current.classList.add('expanded');
            }
            current = current.parentElement;
        }
    }

    // Updates which header is marked as the "current" header in the sidebar.
    // This is done with a virtual Y threshold, where headers at or below
    // that line will be considered the current one.
    function updateCurrentHeader() {
        if (!headers || !headers.length) {
            return;
        }

        // Reset the classes, which will be rebuilt below.
        const els = document.getElementsByClassName('current-header');
        for (const el of els) {
            el.classList.remove('current-header');
        }
        for (const toggle of headerToggles) {
            toggle.classList.remove('expanded');
        }

        // Find the last header that is above the threshold.
        let lastHeader = null;
        for (const header of headers) {
            const rect = header.getBoundingClientRect();
            if (rect.top <= threshold) {
                lastHeader = header;
            } else {
                break;
            }
        }
        if (lastHeader === null) {
            lastHeader = headers[0];
            const rect = lastHeader.getBoundingClientRect();
            const windowHeight = window.innerHeight;
            if (rect.top >= windowHeight) {
                return;
            }
        }

        // Get the anchor in the summary.
        const href = '#' + lastHeader.id;
        const a = [...document.querySelectorAll('.header-in-summary')]
            .find(element => element.getAttribute('href') === href);
        if (!a) {
            return;
        }

        a.classList.add('current-header');

        updateHeaderExpanded(a);
    }

    // Updates which header is "current" based on the threshold line.
    function reloadCurrentHeader() {
        if (disableScroll) {
            return;
        }
        updateThreshold();
        updateCurrentHeader();
    }


    // When clicking on a header in the sidebar, this adjusts the threshold so
    // that it is located next to the header. This is so that header becomes
    // "current".
    function headerThresholdClick(event) {
        // See disableScroll description why this is done.
        disableScroll = true;
        setTimeout(() => {
            disableScroll = false;
        }, 100);
        // requestAnimationFrame is used to delay the update of the "current"
        // header until after the scroll is done, and the header is in the new
        // position.
        requestAnimationFrame(() => {
            requestAnimationFrame(() => {
                // Closest is needed because if it has child elements like <code>.
                const a = event.target.closest('a');
                const href = a.getAttribute('href');
                const targetId = href.substring(1);
                const targetElement = document.getElementById(targetId);
                if (targetElement) {
                    threshold = targetElement.getBoundingClientRect().bottom;
                    updateCurrentHeader();
                }
            });
        });
    }

    // Takes the nodes from the given head and copies them over to the
    // destination, along with some filtering.
    function filterHeader(source, dest) {
        const clone = source.cloneNode(true);
        clone.querySelectorAll('mark').forEach(mark => {
            mark.replaceWith(...mark.childNodes);
        });
        dest.append(...clone.childNodes);
    }

    // Scans page for headers and adds them to the sidebar.
    document.addEventListener('DOMContentLoaded', function() {
        const activeSection = document.querySelector('#mdbook-sidebar .active');
        if (activeSection === null) {
            return;
        }

        const main = document.getElementsByTagName('main')[0];
        headers = Array.from(main.querySelectorAll('h2, h3, h4, h5, h6'))
            .filter(h => h.id !== '' && h.children.length && h.children[0].tagName === 'A');

        if (headers.length === 0) {
            return;
        }

        // Build a tree of headers in the sidebar.

        const stack = [];

        const firstLevel = parseInt(headers[0].tagName.charAt(1));
        for (let i = 1; i < firstLevel; i++) {
            const ol = document.createElement('ol');
            ol.classList.add('section');
            if (stack.length > 0) {
                stack[stack.length - 1].ol.appendChild(ol);
            }
            stack.push({level: i + 1, ol: ol});
        }

        // The level where it will start folding deeply nested headers.
        const foldLevel = 3;

        for (let i = 0; i < headers.length; i++) {
            const header = headers[i];
            const level = parseInt(header.tagName.charAt(1));

            const currentLevel = stack[stack.length - 1].level;
            if (level > currentLevel) {
                // Begin nesting to this level.
                for (let nextLevel = currentLevel + 1; nextLevel <= level; nextLevel++) {
                    const ol = document.createElement('ol');
                    ol.classList.add('section');
                    const last = stack[stack.length - 1];
                    const lastChild = last.ol.lastChild;
                    // Handle the case where jumping more than one nesting
                    // level, which doesn't have a list item to place this new
                    // list inside of.
                    if (lastChild) {
                        lastChild.appendChild(ol);
                    } else {
                        last.ol.appendChild(ol);
                    }
                    stack.push({level: nextLevel, ol: ol});
                }
            } else if (level < currentLevel) {
                while (stack.length > 1 && stack[stack.length - 1].level > level) {
                    stack.pop();
                }
            }

            const li = document.createElement('li');
            li.classList.add('header-item');
            li.classList.add('expanded');
            if (level < foldLevel) {
                li.classList.add('expanded');
            }
            const span = document.createElement('span');
            span.classList.add('chapter-link-wrapper');
            const a = document.createElement('a');
            span.appendChild(a);
            a.href = '#' + header.id;
            a.classList.add('header-in-summary');
            filterHeader(header.children[0], a);
            a.addEventListener('click', headerThresholdClick);
            const nextHeader = headers[i + 1];
            if (nextHeader !== undefined) {
                const nextLevel = parseInt(nextHeader.tagName.charAt(1));
                if (nextLevel > level && level >= foldLevel) {
                    const toggle = document.createElement('a');
                    toggle.classList.add('chapter-fold-toggle');
                    toggle.classList.add('header-toggle');
                    toggle.addEventListener('click', () => {
                        li.classList.toggle('expanded');
                    });
                    const toggleDiv = document.createElement('div');
                    toggleDiv.textContent = '❱';
                    toggle.appendChild(toggleDiv);
                    span.appendChild(toggle);
                    headerToggles.push(li);
                }
            }
            li.appendChild(span);

            const currentParent = stack[stack.length - 1];
            currentParent.ol.appendChild(li);
        }

        const onThisPage = document.createElement('div');
        onThisPage.classList.add('on-this-page');
        onThisPage.append(stack[0].ol);
        const activeItemSpan = activeSection.parentElement;
        activeItemSpan.after(onThisPage);
    });

    document.addEventListener('DOMContentLoaded', reloadCurrentHeader);
    document.addEventListener('scroll', reloadCurrentHeader, { passive: true });
})();

