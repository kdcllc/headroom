using System.Reflection;
using NetArchTest.Rules;
using Xunit;

namespace Architecture.Tests;

// The contract's 4-layer rule (references/contract.md section 10): domain imports no other layer,
// application imports only domain, and infrastructure and interfaces may import each other (an
// Api `Program` composes Infrastructure, so there is no adapter peer rule).
// A failure message carries one machine line, `ARCH|<rule>|<TypeA>;<TypeB>`, that the
// software-design gate turns into `path:line rule message`.
public class LayeringTests
{
    private enum Layer { None, Domain, Application, Infrastructure, Interfaces }

    // The root is the longest common dot-prefix of the production namespaces that contain a layer
    // segment, cut before the first layer-naming segment (contract section 10): `App` for
    // `App.Domain` and `App.Domain.Interfaces`, empty for unprefixed `Domain` and `Application`.
    // The layer of a namespace is the first segment after the root that names a layer, so
    // `App.Domain.Interfaces` is domain and `App.Application.Interfaces` is application.
    private static string[] Segments(string? ns) =>
        (ns ?? "").Split('.', StringSplitOptions.RemoveEmptyEntries);

    private static string[] RootOf(IEnumerable<string?> namespaces)
    {
        string[]? root = null;
        foreach (var ns in namespaces)
        {
            var segments = Segments(ns);
            var layerAt = Array.FindIndex(segments, s => Name(s) != Layer.None);
            if (layerAt < 0) continue;
            var prefix = segments.Take(layerAt).ToArray();
            root = root is null
                ? prefix
                : root.Zip(prefix, (x, y) => (x, y)).TakeWhile(p => p.x == p.y).Select(p => p.x).ToArray();
        }
        return root ?? Array.Empty<string>();
    }

    private static Layer Classify(string? ns, int rootLength)
    {
        foreach (var segment in Segments(ns).Skip(rootLength))
        {
            var layer = Name(segment);
            if (layer != Layer.None) return layer;
        }
        return Layer.None;
    }

    private static Layer Name(string segment) => segment switch
    {
        "Domain" => Layer.Domain,
        "Application" => Layer.Application,
        "Infrastructure" => Layer.Infrastructure,
        "Presentation" or "Web" or "Api" or "Interfaces" => Layer.Interfaces,
        _ => Layer.None,
    };

    private static Assembly[] ProductionAssemblies()
    {
        var names = typeof(LayeringTests).Assembly
            .GetCustomAttributes<AssemblyMetadataAttribute>()
            .Where(m => m.Key == "ProductionAssemblies")
            .SelectMany(m => (m.Value ?? "").Split(';', StringSplitOptions.RemoveEmptyEntries));
        return names.Select(n => Assembly.Load(new AssemblyName(n))).ToArray();
    }

    private static string[] NamespacesOf(Assembly[] assemblies, params Layer[] layers) =>
        NamespacesOf(assemblies, layers, RootOf(AllNamespaces(assemblies)).Length);

    private static string?[] AllNamespaces(Assembly[] assemblies) =>
        assemblies.SelectMany(a => a.GetTypes()).Select(t => t.Namespace).Distinct().ToArray();

    private static string[] NamespacesOf(Assembly[] assemblies, Layer[] layers, int rootLength) =>
        AllNamespaces(assemblies)
            .Where(ns => !string.IsNullOrEmpty(ns) && layers.Contains(Classify(ns, rootLength)))
            .Select(ns => ns!)
            .ToArray();

    // Types in `from` layers must not depend on any type in `forbidden` layers.
    private static void AssertNoDependency(string rule, Layer[] from, Layer[] forbidden)
    {
        var assemblies = ProductionAssemblies();
        var sources = NamespacesOf(assemblies, from);
        var targets = NamespacesOf(assemblies, forbidden);
        if (sources.Length == 0 || targets.Length == 0) return; // nothing to check yet

        var exact = "^(" + string.Join("|", sources.Select(System.Text.RegularExpressions.Regex.Escape)) + ")$";
        var result = Types.InAssemblies(assemblies)
            .That().ResideInNamespaceMatching(exact)
            .ShouldNot().HaveDependencyOnAny(targets)
            .GetResult();

        Assert.True(result.IsSuccessful,
            "ARCH|" + rule + "|" + string.Join(";", result.FailingTypeNames ?? Array.Empty<string>()));
    }

    [Fact]
    [Trait("Category", "Architecture")]
    public void Domain_does_not_depend_on_outer_layers() =>
        AssertNoDependency("domain-no-outer-layer",
            new[] { Layer.Domain },
            new[] { Layer.Application, Layer.Infrastructure, Layer.Interfaces });

    [Fact]
    [Trait("Category", "Architecture")]
    public void Application_does_not_depend_on_adapters() =>
        AssertNoDependency("application-no-adapter",
            new[] { Layer.Application },
            new[] { Layer.Infrastructure, Layer.Interfaces });
}
