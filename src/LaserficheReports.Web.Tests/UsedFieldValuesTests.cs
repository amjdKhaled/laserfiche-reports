using LaserficheReports.Application.Interfaces;
using LaserficheReports.Domain.Common;
using LaserficheReports.Domain.Entities;
using LaserficheReports.Web;
using Microsoft.Extensions.Caching.Memory;
using Xunit;

namespace LaserficheReports.Web.Tests;

/// <summary>Owner decision N9 (2026-12-20): the values documents carry, not the template list's test values.</summary>
public class UsedFieldValuesTests
{
    private static LFSearchResult Row(int id, params (string Field, string Value)[] values) => new()
    {
        EntryId = id, Name = "وثيقة " + id, EntryType = LFEntryType.Document,
        Fields = values.Select(v => new LFSearchField(v.Field, [v.Value], false)).ToArray()
    };

    [Fact]
    public void ListFieldsAndOwnerNamedTextFieldsAreRead()
    {
        var fields = new[]
        {
            new LFFieldDefinition { Name = "التصنيف الرئيسي للوثيقة*", FieldType = "List" },
            new LFFieldDefinition { Name = "نوع الوثيقة*", FieldType = "String" },
            new LFFieldDefinition { Name = "ملاحظة", FieldType = "String" },
            new LFFieldDefinition { Name = "حقل [غريب]", FieldType = "List" },
        };
        Assert.Equal(["التصنيف الرئيسي للوثيقة*", "نوع الوثيقة*"], UsedFieldValues.FieldNames(fields, ["نوع الوثيقة*"]));
    }

    [Fact]
    public async Task ValuesAreCountedMostUsedFirstAndCachedPerUser()
    {
        var search = new Searches(_ => [
            Row(1, ("التصنيف الرئيسي للوثيقة*", "وثائق الإسكان")),
            Row(2, ("التصنيف الرئيسي للوثيقة*", "وثائق الإسكان")),
            Row(3, ("التصنيف الرئيسي للوثيقة*", "وثائق الموارد البشرية"), ("نوع الوثيقة*", "الوثائق والمحفوظات الادارية")),
            Row(4, ("ملاحظة", "غير مطلوب")),
        ]);
        using var cache = new MemoryCache(new MemoryCacheOptions());
        string[] names = ["التصنيف الرئيسي للوثيقة*", "نوع الوثيقة*"];

        var first = await UsedFieldValues.ReadAsync(search, names, cache, "repo:amjd", default);
        var again = await UsedFieldValues.ReadAsync(search, names, cache, "repo:amjd", default);
        await UsedFieldValues.ReadAsync(search, names, cache, "repo:other", default);

        Assert.Equal("complete", first.Status);
        Assert.Equal(new[] { "وثائق الإسكان", "وثائق الموارد البشرية" }, first.Values["التصنيف الرئيسي للوثيقة*"]);
        Assert.Equal(new[] { "الوثائق والمحفوظات الادارية" }, first.Values["نوع الوثيقة*"]);
        Assert.False(first.Values.ContainsKey("ملاحظة"));
        Assert.Same(first, again);
        // One search per ten fields and user: the second read came from the cache, the other user searched again.
        Assert.Equal(2, search.Calls.Count);
        Assert.All(search.Calls, call => Assert.Contains("{[]:[التصنيف الرئيسي للوثيقة*]<>\"\"}", call));
        Assert.All(search.ReadAll, Assert.True);
    }

    [Fact]
    public async Task AHugeRepositoryFallsBackToTheNewestDocuments()
    {
        var search = new Searches(readAll => readAll
            ? throw new ArgumentException("نطاق التقرير كبير.")
            : [Row(9, ("الادارة", "إدارة الموارد البشرية"))]);
        var result = await UsedFieldValues.ReadAsync(search, ["الادارة"], null, null, default);
        Assert.Equal("partial", result.Status);
        Assert.Equal(new[] { "إدارة الموارد البشرية" }, result.Values["الادارة"]);
    }

    [Fact]
    public void ARequiredFieldNameKeepsItsStarButAValueCannotBeAWildcard()
    {
        // «التصنيف الرئيسي للوثيقة*» and «تاريخ المعاملة - م*» were rejected as invalid names before 2026-12-20.
        LFFieldDefinition[] fields = [new() { Name = "التصنيف الرئيسي للوثيقة*", FieldType = "List" }];
        Assert.Equal("{[]:[التصنيف الرئيسي للوثيقة*]=\"وثائق الإسكان\"}", StructuredRepositoryQuery.Compile(
            new("التصنيف الرئيسي للوثيقة*", "equals", "وثائق الإسكان"), fields, new DateOnly(2026, 12, 20)));
        Assert.Throws<ArgumentException>(() => StructuredRepositoryQuery.Compile(
            new("التصنيف الرئيسي للوثيقة*", "equals", "وثائق*"), fields, new DateOnly(2026, 12, 20)));
    }

    private sealed class Searches(Func<bool, LFSearchResult[]> rows) : ILaserficheSearchService
    {
        public List<string> Calls { get; } = [];
        public List<bool> ReadAll { get; } = [];
        public Task<PagedResult<LFSearchResult>> QueryAsync(string expression, int page, int pageSize,
            string sort = "creationTime desc", string? field = null, bool readAll = false, CancellationToken cancellationToken = default,
            IReadOnlyList<string>? projectedFields = null)
        {
            Calls.Add(expression); ReadAll.Add(readAll);
            var items = rows(readAll);
            return Task.FromResult(new PagedResult<LFSearchResult> { Items = items, TotalCount = items.Length, IsTotalCountExact = true, PageSize = pageSize });
        }
        public Task<PagedResult<LFSearchResult>> SimpleSearchAsync(string query, int page, int pageSize, CancellationToken ct = default) => throw new NotSupportedException();
        public Task<PagedResult<LFSearchResult>> AdvancedSearchAsync(string query, int page, int pageSize, CancellationToken ct = default) => throw new NotSupportedException();
        public Task<PagedResult<LFSearchResult>> SearchByTemplateAsync(string template, int page, int pageSize, CancellationToken ct = default) => throw new NotSupportedException();
        public Task<PagedResult<LFSearchResult>> SearchByFieldAsync(string field, string value, int page, int pageSize, CancellationToken ct = default) => throw new NotSupportedException();
    }
}
