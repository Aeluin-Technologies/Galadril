package galadril.lint;

import dev.detekt.api.FileProcessListener;
import org.jetbrains.kotlin.analysis.api.AnalyzeKt;
import org.jetbrains.kotlin.analysis.api.components.KaDiagnosticCheckerFilter;
import org.jetbrains.kotlin.analysis.api.diagnostics.KaSeverity;
import org.jetbrains.kotlin.psi.KtFile;

/** Runs before rule suppression. The Bazel runner requires a receipt per analyzed source. */
public final class PolicyListener implements FileProcessListener {
    @Override public String getId() { return "GaladrilPolicy"; }

    @Override public void onProcess(KtFile file) {
        AnalyzeKt.analyze(file, session -> {
            var visitor = new Policy(session, file);
            var filter = KaDiagnosticCheckerFilter.ONLY_COMMON_CHECKERS;
            for (var diagnostic : session.collectDiagnostics(file, filter)) {
                if (diagnostic.getSeverity() == KaSeverity.ERROR) {
                    visitor.reject(diagnostic.getPsi(), diagnostic.getFactoryName());
                }
            }
            file.accept(visitor);
            return kotlin.Unit.INSTANCE;
        });
        System.out.println("GALADRIL_FILE " + file.getVirtualFilePath());
    }
}
