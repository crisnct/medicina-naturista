-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Adds 223 essential oils that the catalog lacked, as products of the category `uleiuri esentiale`
-- (no family and no Latin name, like the existing oils), plus the alias `ulei esential de <english
-- name>` of migration 027 for every new oil whose alias would not repeat a name already in use.
-- Existing rows are not touched. This changes the herb catalog (`catalog_identity`): resynchronize
-- the associations with `build_hybrid_index --rebuild-herbs-only`, then prepare and publish the
-- positive tops (level 1) and the safety lists (level 2) again; until then both read as stale.
-- The bioactive substances of level 8 (and the levels that rest on them) have 223 new products to
-- compute. The new names are refused when any of them is already carried by a product or an alias.
CREATE TEMP TABLE new_oils (ro TEXT PRIMARY KEY, en TEXT NOT NULL) ON COMMIT DROP;
INSERT INTO new_oils (ro, en) VALUES
    ('ulei esential de tuia gigantica', 'arborvitae essential oil'),
    ('ulei esential de cedru galben de Alaska', 'Alaska yellow cedar essential oil'),
    ('ulei esential de chiparos de Arizona', 'Arizona cypress essential oil'),
    ('ulei esential de pin de Alep', 'Aleppo pine essential oil'),
    ('ulei esential de pin negru', 'Austrian pine essential oil'),
    ('ulei esential de artemisia annua', 'annual wormwood essential oil'),
    ('ulei esential de artemisia afra', 'African wormwood essential oil'),
    ('ulei esential de boabe de paradis', 'alligator pepper essential oil'),
    ('ulei esential de ocimum gratissimum', 'African basil essential oil'),
    ('ulei esential de agastache foeniculum', 'anise hyssop essential oil'),
    ('ulei esential de ammoniacum', 'ammoniacum essential oil'),
    ('ulei esential de angostura', 'angostura bark essential oil'),
    ('ulei esential de atractylodes - rizomi', 'atractylodes rhizome essential oil'),
    ('ulei esential de arnica', 'arnica essential oil'),
    ('ulei esential de acacia cassie', 'acacia cassie essential oil'),
    ('ulei esential de mentha suaveolens', 'apple mint essential oil'),
    ('ulei esential de ageratum', 'ageratum essential oil'),
    ('ulei esential de arar', 'arar essential oil'),
    ('ulei esential de balsam de Peru', 'balsam of Peru essential oil'),
    ('ulei esential de balsam de Tolu', 'balsam of Tolu essential oil'),
    ('ulei esential de benzoin', 'benzoin essential oil'),
    ('ulei esential de betel - frunze', 'betel leaf essential oil'),
    ('ulei esential de bael - frunze', 'bael leaf essential oil'),
    ('ulei esential de mesteacan', 'birch essential oil'),
    ('ulei esential de chimen negru - seminte', 'black cumin seed essential oil'),
    ('ulei esential de coacaz negru - muguri', 'black currant bud essential oil'),
    ('ulei esential de lotus albastru', 'blue lotus essential oil'),
    ('ulei esential de boldo - frunze', 'boldo leaf essential oil'),
    ('ulei esential de boronia', 'boronia essential oil'),
    ('ulei esential de buchu - frunze', 'buchu leaf essential oil'),
    ('ulei esential de mana lui Buddha', 'Buddha''s hand essential oil'),
    ('ulei esential de monarda didyma', 'bee balm essential oil'),
    ('ulei esential de leurda', 'bear''s garlic essential oil'),
    ('ulei esential de cardamom negru', 'black cardamom essential oil'),
    ('ulei esential de ammi majus', 'bishop''s weed essential oil'),
    ('ulei esential de cade', 'cade essential oil'),
    ('ulei esential de calaminta', 'calamint essential oil'),
    ('ulei esential de calamansi', 'calamansi essential oil'),
    ('ulei esential de eriocephalus africanus', 'cape snowbush essential oil'),
    ('ulei esential de eriocephalus punctulatus', 'cape chamomile essential oil'),
    ('ulei esential de cascarilla', 'cascarilla essential oil'),
    ('ulei esential de cedru chinezesc', 'Chinese cedarwood essential oil'),
    ('ulei esential de cedru de Liban', 'cedar of Lebanon essential oil'),
    ('ulei esential de cedrat', 'citron essential oil'),
    ('ulei esential de cafea', 'coffee essential oil'),
    ('ulei esential de balsamita', 'costmary essential oil'),
    ('ulei esential de coleus amboinicus', 'Cuban oregano essential oil'),
    ('ulei esential de curry - frunze', 'curry leaf essential oil'),
    ('ulei esential de cypriol', 'cypriol essential oil'),
    ('ulei esential de dictam de Creta', 'Cretan dittany essential oil'),
    ('ulei esential de camel grass', 'camel grass essential oil'),
    ('ulei esential de trandafir centifolia', 'cabbage rose essential oil'),
    ('ulei esential de batranis', 'Canadian fleabane essential oil'),
    ('ulei esential de damiana', 'damiana essential oil'),
    ('ulei esential de dong quai - radacina', 'dong quai root essential oil'),
    ('ulei esential de angelica dahurica - radacina', 'Dahurian angelica root essential oil'),
    ('ulei esential de zambru pitic siberian', 'dwarf Siberian pine essential oil'),
    ('ulei esential de melisa turceasca', 'dragonhead essential oil'),
    ('ulei esential de liatris', 'deertongue essential oil'),
    ('ulei esential de epazote', 'epazote essential oil'),
    ('ulei esential de soc - flori', 'elderflower essential oil'),
    ('ulei esential de eucalipt kochii', 'eucalyptus kochii essential oil'),
    ('ulei esential de eucalipt macarthurii', 'eucalyptus macarthurii essential oil'),
    ('ulei esential de eucalipt camaldulensis', 'eucalyptus camaldulensis essential oil'),
    ('ulei esential de eucalipt loxophleba', 'eucalyptus loxophleba essential oil'),
    ('ulei esential de eucalipt cneorifolia', 'eucalyptus cneorifolia essential oil'),
    ('ulei esential de eucalipt sideroxylon', 'eucalyptus sideroxylon essential oil'),
    ('ulei esential de eucalipt leucoxylon', 'eucalyptus leucoxylon essential oil'),
    ('ulei esential de eucalipt tereticornis', 'eucalyptus tereticornis essential oil'),
    ('ulei esential de eucalipt dumosa', 'eucalyptus dumosa essential oil'),
    ('ulei esential de tufanica', 'feverfew essential oil'),
    ('ulei esential de schinduf - seminte', 'fenugreek seed essential oil'),
    ('ulei esential de tamaie occulta', 'frankincense occulta essential oil'),
    ('ulei esential de frangipani', 'frangipani essential oil'),
    ('ulei esential de salvie dorisiana', 'fruit sage essential oil'),
    ('ulei esential de galanga', 'galangal essential oil'),
    ('ulei esential de gardenia', 'gardenia essential oil'),
    ('ulei esential de guava - frunze', 'guava leaf essential oil'),
    ('ulei esential de guggul', 'guggul essential oil'),
    ('ulei esential de balsam de gurjun', 'gurjun balsam essential oil'),
    ('ulei esential de salvie fruticosa', 'Greek sage essential oil'),
    ('ulei esential de hedychium', 'ginger lily essential oil'),
    ('ulei esential de hamei', 'hops essential oil'),
    ('ulei esential de untisor', 'horehound essential oil'),
    ('ulei esential de hrean - radacina', 'horseradish root essential oil'),
    ('ulei esential de monarda punctata', 'horsemint essential oil'),
    ('ulei esential de caprifoi', 'honeysuckle essential oil'),
    ('ulei esential de iris - radacina', 'iris root essential oil'),
    ('ulei esential de cedru de tamaie', 'incense cedar essential oil'),
    ('ulei esential de dafin indian - frunze', 'Indian bay leaf essential oil'),
    ('ulei esential de pin bancsian', 'jack pine essential oil'),
    ('ulei esential de piper japonez', 'Japanese pepper essential oil'),
    ('ulei esential de ienupar - frunze', 'juniper leaf essential oil'),
    ('ulei esential de kewda', 'kewda essential oil'),
    ('ulei esential de kencur - rizomi', 'kencur essential oil'),
    ('ulei esential de brad coreean', 'Korean fir essential oil'),
    ('ulei esential de pin coreean - ace', 'Korean pine needle essential oil'),
    ('ulei esential de lantana', 'lantana essential oil'),
    ('ulei esential de larice', 'larch essential oil'),
    ('ulei esential de santolina', 'lavender cotton essential oil'),
    ('ulei esential de monarda citriodora', 'lemon bergamot essential oil'),
    ('ulei esential de lippia javanica', 'lemon bush essential oil'),
    ('ulei esential de linaloe', 'linaloe essential oil'),
    ('ulei esential de pin contorta', 'lodgepole pine essential oil'),
    ('ulei esential de piper lung', 'long pepper essential oil'),
    ('ulei esential de kuromoji', 'kuromoji essential oil'),
    ('ulei esential de khella - seminte', 'khella seed essential oil'),
    ('ulei esential de zambila', 'hyacinth essential oil'),
    ('ulei esential de galanga mica - rizomi', 'lesser galangal rhizome essential oil'),
    ('ulei esential de pin palustris', 'longleaf pine essential oil'),
    ('ulei esential de pin Jeffrey', 'Jeffrey pine essential oil'),
    ('ulei esential de tei - flori', 'linden blossom essential oil'),
    ('ulei esential de iasomie sambac', 'jasmine sambac essential oil'),
    ('ulei esential de tamaie dalzielii', 'frankincense dalzielii essential oil'),
    ('ulei esential de eucalipt elata', 'eucalyptus elata essential oil'),
    ('ulei esential de eucalipt goniocalyx', 'eucalyptus goniocalyx essential oil'),
    ('ulei esential de eucalipt horistes', 'eucalyptus horistes essential oil'),
    ('ulei esential de eucalipt oleosa', 'eucalyptus oleosa essential oil'),
    ('ulei esential de eucalipt olida', 'eucalyptus olida essential oil'),
    ('ulei esential de eucalipt viridis', 'eucalyptus viridis essential oil'),
    ('ulei esential de henna - flori', 'henna flower essential oil'),
    ('ulei esential de jonquil', 'jonquil essential oil'),
    ('ulei esential de anason stelat japonez', 'Japanese star anise essential oil'),
    ('ulei esential de ginseng - radacina', 'ginseng root essential oil'),
    ('ulei esential de branca ursului - fructe', 'hogweed fruit essential oil'),
    ('ulei esential de echinacea - flori', 'echinacea flower essential oil'),
    ('ulei esential de mastic', 'mastic essential oil'),
    ('ulei esential de mimoza', 'mimosa essential oil'),
    ('ulei esential de monarda', 'monarda essential oil'),
    ('ulei esential de muhuhu', 'muhuhu essential oil'),
    ('ulei esential de massoia - scoarta', 'massoia bark essential oil'),
    ('ulei esential de oregano mexican', 'Mexican oregano essential oil'),
    ('ulei esential de ghimbir mango - rizomi', 'mango ginger essential oil'),
    ('ulei esential de galbenele', 'marigold essential oil'),
    ('ulei esential de mate', 'mate essential oil'),
    ('ulei esential de cyperus rotundus - tuberculi', 'nutgrass essential oil'),
    ('ulei esential de nerolina', 'nerolina essential oil'),
    ('ulei esential de iasomie de noapte', 'night-blooming jasmine essential oil'),
    ('ulei esential de muschi de stejar', 'oakmoss essential oil'),
    ('ulei esential de lemn de stejar', 'oakwood essential oil'),
    ('ulei esential de osmanthus', 'osmanthus essential oil'),
    ('ulei esential de perilla', 'perilla essential oil'),
    ('ulei esential de schinus molle', 'Peruvian pepper tree essential oil'),
    ('ulei esential de chiparos de Lawson', 'Port Orford cedar essential oil'),
    ('ulei esential de pin ponderosa', 'ponderosa pine essential oil'),
    ('ulei esential de pin pinyon', 'pinyon pine essential oil'),
    ('ulei esential de pomelo', 'pomelo essential oil'),
    ('ulei esential de lotus roz', 'pink lotus essential oil'),
    ('ulei esential de gutui', 'quince essential oil'),
    ('ulei esential de rododendron', 'rhododendron essential oil'),
    ('ulei esential de fenicul de mare', 'rock samphire essential oil'),
    ('ulei esential de trandafir rugosa', 'rugosa rose essential oil'),
    ('ulei esential de sofran', 'saffron essential oil'),
    ('ulei esential de sasafras - radacina', 'sassafras root essential oil'),
    ('ulei esential de molid de Sitka', 'Sitka spruce essential oil'),
    ('ulei esential de molid sarbesc', 'Serbian spruce essential oil'),
    ('ulei esential de molid siberian', 'Siberian spruce essential oil'),
    ('ulei esential de pin siberian - ace', 'Siberian pine needle essential oil'),
    ('ulei esential de cimbru spaniol', 'Spanish thyme essential oil'),
    ('ulei esential de oregano spaniol', 'Spanish oregano essential oil'),
    ('ulei esential de piper de Sichuan', 'Sichuan pepper essential oil'),
    ('ulei esential de storax', 'storax essential oil'),
    ('ulei esential de sabina', 'savin essential oil'),
    ('ulei esential de myrica gale', 'sweet gale essential oil'),
    ('ulei esential de schisandra', 'schisandra essential oil'),
    ('ulei esential de lemnul-domnului', 'southernwood essential oil'),
    ('ulei esential de iarba dulce', 'sweetgrass essential oil'),
    ('ulei esential de mandarina satsuma', 'satsuma mandarin essential oil'),
    ('ulei esential de sudachi', 'sudachi essential oil'),
    ('ulei esential de sumbul - radacina', 'sumbul root essential oil'),
    ('ulei esential de sagebrush', 'sagebrush essential oil'),
    ('ulei esential de scotch spearmint', 'Scotch spearmint essential oil'),
    ('ulei esential de sweet cicely', 'sweet cicely essential oil'),
    ('ulei esential de spartium', 'Spanish broom essential oil'),
    ('ulei esential de zada americana', 'tamarack essential oil'),
    ('ulei esential de piper de Tasmania', 'Tasmanian pepper essential oil'),
    ('ulei esential de ceai - frunze', 'tea leaf essential oil'),
    ('ulei esential de tutun - frunze', 'tobacco leaf essential oil'),
    ('ulei esential de tuberoza', 'tuberose essential oil'),
    ('ulei esential de strugurii-ursului - frunze', 'uva-ursi leaf essential oil'),
    ('ulei esential de verbina', 'vervain essential oil'),
    ('ulei esential de rau ram', 'Vietnamese coriander essential oil'),
    ('ulei esential de violeta - frunze', 'violet leaf essential oil'),
    ('ulei esential de menta de apa', 'water mint essential oil'),
    ('ulei esential de chiparos alb australian', 'white cypress essential oil'),
    ('ulei esential de salvie alba', 'white sage essential oil'),
    ('ulei esential de xylopia - fructe', 'xylopia fruit essential oil'),
    ('ulei esential de yerba santa - frunze', 'yerba santa leaf essential oil'),
    ('ulei esential de za''atar', 'za''atar essential oil'),
    ('ulei esential de zanthoxylum', 'zanthoxylum essential oil'),
    ('ulei esential de zdravetz', 'zdravetz essential oil'),
    ('ulei esential de zedoar', 'zedoary essential oil'),
    ('ulei esential de ghimbir zerumbet', 'zerumbet ginger essential oil'),
    ('ulei esential de camphor basil', 'camphor basil essential oil'),
    ('ulei esential de cerfuil', 'chervil essential oil'),
    ('ulei esential de scortisoara de Saigon - scoarta', 'Saigon cinnamon bark essential oil'),
    ('ulei esential de scortisoara indoneziana - scoarta', 'Indonesian cinnamon bark essential oil'),
    ('ulei esential de scortisoara de Taiwan - frunze', 'Taiwan cinnamon leaf essential oil'),
    ('ulei esential de copal alb', 'copal blanco essential oil'),
    ('ulei esential de garoafa - flori', 'carnation flower essential oil'),
    ('ulei esential de cacao', 'cocoa essential oil'),
    ('ulei esential de teucrium marum', 'cat thyme essential oil'),
    ('ulei esential de crizantema - flori', 'chrysanthemum flower essential oil'),
    ('ulei esential de chinotto - coaja', 'chinotto peel essential oil'),
    ('ulei esential de telina - frunze', 'celery leaf essential oil'),
    ('ulei esential de eucalipt gunnii', 'cider gum eucalyptus essential oil'),
    ('ulei esential de brad nordmann', 'Nordmann fir essential oil'),
    ('ulei esential de brad de sahalin', 'Sakhalin fir essential oil'),
    ('ulei esential de elsholtzia', 'elsholtzia essential oil'),
    ('ulei esential de ceai de munte grecesc', 'Greek mountain tea essential oil'),
    ('ulei esential de houttuynia', 'fish mint essential oil'),
    ('ulei esential de dumbravnic', 'germander essential oil'),
    ('ulei esential de pin de Yunnan - ace', 'Yunnan pine needle essential oil'),
    ('ulei esential de drimys - scoarta', 'Winter''s bark essential oil'),
    ('ulei esential de ceapa cioreasca', 'Welsh onion essential oil'),
    ('ulei esential de micsunea galbena', 'wallflower essential oil'),
    ('ulei esential de warionia', 'warionia essential oil'),
    ('ulei esential de zataria', 'zataria essential oil'),
    ('ulei esential de curcuma - frunze', 'turmeric leaf essential oil'),
    ('ulei esential de cimbru - chemotip borneol', 'thyme borneol chemotype essential oil'),
    ('ulei esential de torch ginger', 'torch ginger essential oil'),
    ('ulei esential de valeriana indiana - radacina', 'Indian valerian root essential oil'),
    ('ulei esential de wasabi', 'wasabi essential oil');

-- A new name must not repeat another new name, nor a name already carried by a product or an alias
-- (compared without diacritics, case or punctuation).
DO $guard$
BEGIN
    IF (SELECT count(*) FROM new_oils) <> 223 THEN
        RAISE EXCEPTION 'NEW_ESSENTIAL_OIL_COUNT_MISMATCH';
    END IF;
    IF EXISTS (
        WITH names AS (
            SELECT ro AS source, btrim(regexp_replace(lower(unaccent(ro)), '[^a-z0-9]+', ' ', 'g')) AS name
            FROM new_oils
            UNION ALL
            SELECT en, btrim(regexp_replace(lower(unaccent(en)), '[^a-z0-9]+', ' ', 'g'))
            FROM new_oils
        )
        SELECT 1 FROM names GROUP BY name HAVING count(*) > 1
    ) THEN
        RAISE EXCEPTION 'NEW_ESSENTIAL_OIL_DUPLICATE_IN_BATCH';
    END IF;
    IF EXISTS (
        WITH fresh AS (
            SELECT btrim(regexp_replace(lower(unaccent(ro)), '[^a-z0-9]+', ' ', 'g')) AS name FROM new_oils
            UNION
            SELECT btrim(regexp_replace(lower(unaccent(en)), '[^a-z0-9]+', ' ', 'g')) FROM new_oils
        ), taken AS (
            SELECT ro AS name FROM herbs UNION ALL SELECT en FROM herbs
            UNION ALL SELECT latin FROM herbs WHERE latin IS NOT NULL
            UNION ALL SELECT name FROM herb_aliases
        )
        SELECT 1 FROM fresh JOIN taken
            ON fresh.name = btrim(regexp_replace(lower(unaccent(taken.name)), '[^a-z0-9]+', ' ', 'g'))
    ) THEN
        RAISE EXCEPTION 'NEW_ESSENTIAL_OIL_NAME_EXISTS';
    END IF;
END
$guard$;

CREATE TEMP TABLE new_oils_before ON COMMIT DROP AS SELECT * FROM herbs;
CREATE TEMP TABLE new_oils_aliases_before ON COMMIT DROP AS SELECT * FROM herb_aliases;

INSERT INTO herbs (category, family, latin, ro, en)
SELECT 'uleiuri esentiale', NULL, NULL, ro, en FROM new_oils ORDER BY ro;

-- Same rule as migration 027, only for the oils created above: alias `ulei esential de <english
-- name>` when it differs from both names and no other product or alias already has it.
WITH oil_names AS (
    SELECT h.id AS herb_id,
           'ulei esential de ' || regexp_replace(lower(btrim(h.en)), ' essential oil$', '') AS name
    FROM herbs h
    JOIN new_oils n ON n.ro = h.ro AND n.en = h.en
    WHERE h.category = 'uleiuri esentiale' AND lower(btrim(h.en)) LIKE '% essential oil'
), unambiguous AS (
    SELECT min(herb_id) AS herb_id, name
    FROM oil_names
    GROUP BY name
    HAVING count(DISTINCT herb_id) = 1
)
INSERT INTO herb_aliases (herb_id, name, kind)
SELECT u.herb_id, u.name, 'en_alt'
FROM unambiguous u
JOIN herbs h ON h.id = u.herb_id
WHERE lower(btrim(h.ro)) <> u.name
  AND lower(btrim(h.en)) <> u.name
  AND NOT EXISTS (
      SELECT FROM herbs other
      WHERE other.id <> u.herb_id
        AND (lower(btrim(other.ro)) = u.name OR lower(btrim(other.en)) = u.name)
  )
  AND NOT EXISTS (
      SELECT FROM herb_aliases a
      WHERE lower(btrim(a.name)) = u.name AND a.herb_id <> u.herb_id
  )
ORDER BY u.herb_id, u.name
ON CONFLICT (herb_id, kind, name) DO NOTHING;

DO $verify$
BEGIN
    IF (SELECT count(*) FROM herbs) <> (SELECT count(*) + 223 FROM new_oils_before)
        OR EXISTS (
            SELECT FROM new_oils_before b LEFT JOIN herbs h ON h.id = b.id
            WHERE h.id IS NULL OR ROW(h.category, h.family, h.latin, h.ro, h.en, h.ranking)
                IS DISTINCT FROM ROW(b.category, b.family, b.latin, b.ro, b.en, b.ranking)
        )
        OR (SELECT count(*) FROM new_oils n JOIN herbs h
            ON h.ro = n.ro AND h.en = n.en AND h.category = 'uleiuri esentiale'
            AND h.latin IS NULL AND h.family IS NULL AND h.ranking = 0
            AND h.id > (SELECT max(id) FROM new_oils_before)) <> 223
    THEN
        RAISE EXCEPTION 'NEW_ESSENTIAL_OIL_PUBLICATION_MISMATCH';
    END IF;
    IF EXISTS (
        SELECT FROM new_oils_aliases_before b LEFT JOIN herb_aliases a ON a.id = b.id
        WHERE a.id IS NULL OR ROW(a.herb_id, a.name, a.kind) IS DISTINCT FROM ROW(b.herb_id, b.name, b.kind)
    ) OR EXISTS (
        SELECT FROM herb_aliases a
        WHERE NOT EXISTS (SELECT FROM new_oils_aliases_before b WHERE b.id = a.id)
          AND (a.kind <> 'en_alt' OR a.herb_id <= (SELECT max(id) FROM new_oils_before))
    ) OR (SELECT count(*) FROM herb_aliases) <> (SELECT count(*) + 178 FROM new_oils_aliases_before)
    THEN
        RAISE EXCEPTION 'NEW_ESSENTIAL_OIL_ALIAS_MISMATCH';
    END IF;
END
$verify$;
