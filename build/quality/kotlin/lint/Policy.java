package galadril.lint;

import com.intellij.psi.PsiComment;
import com.intellij.psi.PsiElement;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;
import org.jetbrains.kotlin.analysis.api.KaSession;
import org.jetbrains.kotlin.analysis.api.symbols.KaCallableSymbol;
import org.jetbrains.kotlin.analysis.api.symbols.KaClassLikeSymbol;
import org.jetbrains.kotlin.analysis.api.symbols.KaConstructorSymbol;
import org.jetbrains.kotlin.analysis.api.types.KaClassType;
import org.jetbrains.kotlin.analysis.api.types.KaFlexibleType;
import org.jetbrains.kotlin.analysis.api.types.KaType;
import org.jetbrains.kotlin.idea.references.ReferenceUtilsKt;
import org.jetbrains.kotlin.lexer.KtTokens;
import org.jetbrains.kotlin.psi.KtAnnotationEntry;
import org.jetbrains.kotlin.psi.KtBinaryExpressionWithTypeRHS;
import org.jetbrains.kotlin.psi.KtBlockExpression;
import org.jetbrains.kotlin.psi.KtCallExpression;
import org.jetbrains.kotlin.psi.KtCatchClause;
import org.jetbrains.kotlin.psi.KtClassOrObject;
import org.jetbrains.kotlin.psi.KtDeclaration;
import org.jetbrains.kotlin.psi.KtFile;
import org.jetbrains.kotlin.psi.KtNamedDeclaration;
import org.jetbrains.kotlin.psi.KtNamedFunction;
import org.jetbrains.kotlin.psi.KtPostfixExpression;
import org.jetbrains.kotlin.psi.KtProperty;
import org.jetbrains.kotlin.psi.KtPsiUtil;
import org.jetbrains.kotlin.psi.KtSimpleNameExpression;
import org.jetbrains.kotlin.psi.KtStringTemplateExpression;
import org.jetbrains.kotlin.psi.KtThrowExpression;
import org.jetbrains.kotlin.psi.KtTreeVisitorVoid;
import org.jetbrains.kotlin.psi.KtTypeAlias;
import org.jetbrains.kotlin.psi.KtWhenExpression;

/** Enforces the intake contract using Kotlin syntax, resolved names and inferred types. */
final class Policy extends KtTreeVisitorVoid {
    private static final Set<String> TASKS = Set.of(
            "kotlin.concurrent.thread", "kotlinx.coroutines.GlobalScope",
            "kotlinx.coroutines.MainScope", "kotlinx.coroutines.CoroutineScope",
            "java.lang.Thread", "java.util.Timer", "java.util.concurrent.Executors",
            "java.util.concurrent.CompletableFuture.runAsync",
            "java.util.concurrent.CompletableFuture.supplyAsync");
    private static final Set<String> DANGEROUS = Set.of(
            "java.lang.Runtime", "java.lang.System.exit", "java.lang.System.setSecurityManager",
            "java.lang.Class.forName", "java.lang.ClassLoader", "java.io.ObjectInputStream",
            "kotlin.system.exitProcess", "kotlin.reflect.jvm.isAccessible");
    private static final Set<String> FAILURES = Set.of(
            "kotlin.check", "kotlin.checkNotNull", "kotlin.require", "kotlin.requireNotNull",
            "kotlin.error", "kotlin.TODO", "kotlin.runCatching", "kotlin.getOrThrow",
            "kotlinx.coroutines.runBlocking");
    private static final Pattern NARROWING = Pattern.compile(
            "kotlin\\.(?:(?:Double|Float|Number)\\.to(?:Float|Long|Int|Short|Byte|Char)"
            + "|Long\\.to(?:Double|Float|Int|Short|Byte|Char)|Int\\.to(?:Float|Short|Byte|Char)"
            + "|Short\\.to(?:Byte|Char)|U(?:Long|Int|Short|Byte)\\.to(?:Long|Int|Short|Byte))");
    private static final Pattern SECTION = Pattern.compile(
            "(?m)^\\s*\\*\\s+(Invariant|Errors|Safety):\\h+([A-Za-z\\[].{5,})$");
    // A language signal only. Reviewers assess the technical accuracy of the contract.
    private static final Pattern ENGLISH = Pattern.compile(
            "(?i)\\b(the|is|are|has|and|only|without|through|before|after|their|returns|when|for)\\b");
    private final KaSession context;
    private final KtFile file;
    private final boolean test;
    private final boolean probe;

    Policy(KaSession context, KtFile file) {
        this.context = context;
        this.file = file;
        probe = file.getVirtualFilePath().endsWith("/services/intake-kotlin/interop/galadril/intake/interop/GolInteropTest.kt");
        test = probe || file.getVirtualFilePath().contains("/services/intake-kotlin/src/test/");
    }

    void reject(PsiElement element, String rule) {
        System.out.println("GALADRIL_ERROR " + file.getName() + ":" + element.getTextOffset()
                + " policy." + rule);
    }

    @Override public void visitComment(PsiComment comment) {
        String text = comment.getText().toLowerCase(Locale.ROOT);
        if (text.contains("noinspection") || text.contains("ktlint-disable")
                || text.contains("detekt:disable")) reject(comment, "suppress");
        super.visitComment(comment);
    }

    @Override public void visitAnnotationEntry(KtAnnotationEntry annotation) {
        var reference = annotation.getTypeReference();
        if (reference != null && Set.of("kotlin.Suppress", "java.lang.SuppressWarnings")
                .contains(className(context.getType(reference)))) {
            reject(annotation, "suppress");
        }
        super.visitAnnotationEntry(annotation);
    }

    @Override public void visitNamedDeclaration(KtNamedDeclaration declaration) {
        if (declaration.hasModifier(KtTokens.EXTERNAL_KEYWORD)) reject(declaration, "ffi");
        if ((declaration instanceof KtProperty || declaration instanceof KtNamedFunction)
                && !(declaration.getParent() instanceof KtWhenExpression
                && file.getPackageFqName().asString().equals("galadril.intake.adapter"))) {
            var symbol = context.getSymbol(declaration);
            if (symbol instanceof KaCallableSymbol) {
                inspectType(declaration, ((KaCallableSymbol) symbol).getReturnType(), false);
            }
        }
        if (!test && (declaration instanceof KtClassOrObject || declaration instanceof KtNamedFunction
                || declaration instanceof KtProperty || declaration instanceof KtTypeAlias)
                && !KtPsiUtil.isLocal(declaration) && !declaration.hasModifier(KtTokens.PRIVATE_KEYWORD)
                && !declaration.hasModifier(KtTokens.INTERNAL_KEYWORD)) {
            var doc = declaration.getDocComment();
            if (doc == null || !documented(doc.getText())) reject(declaration, "kdoc");
        }
        super.visitNamedDeclaration(declaration);
    }

    private static boolean documented(String doc) {
        var sections = new java.util.HashSet<String>();
        var matcher = SECTION.matcher(doc);
        while (matcher.find()) {
            String content = matcher.group(2);
            if (content.matches(".*[A-Za-z]+ [A-Za-z]+.*") && !content.contains("TODO")
                    && content.codePoints().noneMatch(c -> Character.isLetter(c)
                            && Character.UnicodeScript.of(c) != Character.UnicodeScript.LATIN)) {
                sections.add(matcher.group(1));
            }
        }
        return sections.containsAll(List.of("Invariant", "Errors", "Safety")) && ENGLISH.matcher(doc).find();
    }

    @Override public void visitPostfixExpression(KtPostfixExpression expression) {
        if (expression.getOperationToken() == KtTokens.EXCLEXCL) reject(expression, "null");
        super.visitPostfixExpression(expression);
    }

    @Override public void visitBinaryWithTypeRHSExpression(KtBinaryExpressionWithTypeRHS expression) {
        reject(expression, "cast");
        super.visitBinaryWithTypeRHSExpression(expression);
    }

    @Override public void visitThrowExpression(KtThrowExpression expression) {
        reject(expression, "exception");
        super.visitThrowExpression(expression);
    }

    @Override public void visitCatchSection(KtCatchClause clause) {
        var parameter = clause.getCatchParameter();
        var reference = parameter == null ? null : parameter.getTypeReference();
        String type = reference == null ? "" : className(context.getType(reference));
        if (Set.of("", "java.lang.Exception", "java.lang.RuntimeException", "kotlin.Throwable",
                "java.lang.Throwable", "java.lang.Error", "java.util.concurrent.CancellationException")
                .contains(type)) reject(clause, "exception");
        super.visitCatchSection(clause);
    }

    @Override public void visitSimpleNameExpression(KtSimpleNameExpression expression) {
        String name = qualifiedName(expression);
        if (!name.isEmpty()) {
            if (name.matches("kotlin[.](?:[A-Za-z]+[.])?toU(?:Int|Long|Short|Byte)")) {
                reject(expression, "unsigned");
            }
            if (name.startsWith("org.apache.camel.")) inspectRoute(expression, name);
            if (name.equals("kotlin.Any")) reject(expression, "any");
            if (TASKS.contains(name)) reject(expression, "task");
            if (NARROWING.matcher(name).matches()) reject(expression, "loss");
            if (!test && FAILURES.contains(name)) reject(expression, "exception");
            if (DANGEROUS.contains(name) || name.startsWith("java.lang.reflect.")
                    || name.startsWith("javax.script.")
                    || (!probe && name.startsWith("java.lang.ProcessBuilder"))) reject(expression, "danger");
            if (name.startsWith("java.lang.foreign.") || name.startsWith("com.sun.jna.")
                    || name.startsWith("sun.misc.Unsafe") || name.startsWith("jdk.internal.")
                    || name.startsWith("java.lang.System.load")) reject(expression, "ffi");
        }
        super.visitSimpleNameExpression(expression);
    }

    @Override public void visitBlockExpression(KtBlockExpression block) {
        for (var statement : block.getStatements()) {
            if (statement instanceof KtDeclaration
                    || context.isUsedAsExpression(statement)) continue;
            var type = context.getExpressionType(statement);
            if (type == null || context.isUnitType(type) || context.isNothingType(type)) continue;
            String name = className(type instanceof KaFlexibleType flexible ? flexible.getLowerBound() : type);
            // The Camel DSL returns its mutable route builder after registering a processor.
            if (file.getPackageFqName().asString().equals("galadril.intake.adapter")
                    && (name.equals("org.apache.camel.model.RouteDefinition")
                    || name.equals("org.apache.camel.model.ProcessorDefinition"))) continue;
            reject(statement, "result");
        }
        super.visitBlockExpression(block);
    }

    private String qualifiedName(KtSimpleNameExpression expression) {
        var target = context.resolveToSymbol(ReferenceUtilsKt.getMainReference(expression));
        if (target instanceof KaConstructorSymbol) {
            var id = ((KaConstructorSymbol) target).getContainingClassId();
            return id == null ? "" : id.asSingleFqName().asString();
        }
        if (target instanceof KaCallableSymbol) {
            var id = ((KaCallableSymbol) target).getCallableId();
            return id == null ? "" : id.asSingleFqName().asString();
        }
        if (target instanceof KaClassLikeSymbol) {
            var id = ((KaClassLikeSymbol) target).getClassId();
            return id == null ? "" : id.asSingleFqName().asString();
        }
        return "";
    }

    private String className(KaType type) {
        var symbol = context.getExpandedSymbol(type);
        return symbol == null || symbol.getClassId() == null
                ? "" : symbol.getClassId().asSingleFqName().asString();
    }

    private void inspectType(KtNamedDeclaration declaration, KaType type, boolean nested) {
        if (type instanceof KaFlexibleType) {
            if (!test && !file.getPackageFqName().asString().equals("galadril.intake.adapter")) {
                reject(declaration, "platform");
            }
            type = ((KaFlexibleType) type).getLowerBound();
        }
        if (className(type).equals("kotlin.Any")) reject(declaration, nested ? "nestedAny" : "any");
        if (type instanceof KaClassType) {
            for (var argument : ((KaClassType) type).getTypeArguments()) {
                if (argument.getType() != null) inspectType(declaration, argument.getType(), true);
            }
        }
    }

    private void inspectRoute(KtSimpleNameExpression expression, String name) {
        String method = name.substring(name.lastIndexOf('.') + 1);
        if (method.equals("getEndpoint")) {
            if (!(expression.getParent() instanceof KtCallExpression call)) {
                reject(expression, "route");
                return;
            }
            var args = call.getValueArguments();
            if (!args.isEmpty() && (args.size() != 2 || !file.getVirtualFilePath()
                    .endsWith("/services/intake-kotlin/src/main/kotlin/galadril/intake/adapter/KafkaLane.kt")
                    || !(args.get(0).getArgumentExpression() instanceof KtStringTemplateExpression uri)
                    || !Set.of("\"kafka:bronze-ingress\"", "\"kafka:bronze-output\"").contains(uri.getText())
                    || args.get(1).getArgumentExpression() == null
                    || !"KafkaEndpoint::class.java".equals(args.get(1).getArgumentExpression().getText()))) {
                reject(expression, "route");
            }
            return;
        }
        if (!test && Set.of("resolveEndpoint", "getComponent", "addComponent", "addEndpoint",
                "getMandatoryEndpoint", "getEndpointRegistry", "createEndpoint").contains(method)) {
            reject(expression, "route");
        }
        if (Set.of("toD", "recipientList", "routingSlip", "dynamicRouter", "fromF", "toF")
                .contains(method)) reject(expression, "route");
        boolean send = method.startsWith("request") || method.startsWith("send")
                || method.startsWith("asyncRequest") || method.startsWith("asyncSend");
        if (send && !method.equals("requestBody")) {
            reject(expression, "route");
            return;
        }
        if (!send && !Set.of("from", "to", "wireTap").contains(method)) return;
        if (!(expression.getParent() instanceof KtCallExpression)) {
            reject(expression, "route");
            return;
        }
        var arguments = ((KtCallExpression) expression.getParent()).getValueArguments();
        if (arguments.isEmpty() || (!send && arguments.size() != 1)) {
            reject(expression, "route");
            return;
        }
        var uri = arguments.get(0).getArgumentExpression();
        if (!(uri instanceof KtStringTemplateExpression)
                || ((KtStringTemplateExpression) uri).hasInterpolation()
                || !uri.getText().matches("\"direct:[a-zA-Z0-9._-]+(?:[?]block=false)?\"")) {
            reject(expression, "route");
        }
    }
}
