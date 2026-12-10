// Reference lists for the spool form: filament makers, usual spool sizes and makers' own named colours.
// Colour tables hold the hex codes a maker publishes for a line. Add a maker or line by adding an entry;
// the form offers the colours when the chosen maker and material match.

export const MAKERS = [
  ['Printer makers', ['Snapmaker', 'Bambu Lab', 'Prusament', 'Creality', 'Anycubic', 'Elegoo', 'Flashforge', 'UltiMaker']],
  ['Everyday and value', ['Polymaker', 'SUNLU', 'Jayo', 'eSUN', 'Hatchbox', 'Overture', 'Inland', 'Duramic', 'Eryone', 'Kingroon', 'Geeetech']],
  ['Engineering and specialty', ['MatterHackers', 'Atomic Filament', '3D-Fuel', 'Proto-pasta', '3DXTech', 'Push Plastic', 'ColorFabb', 'Fillamentum', 'Fiberlogy', 'BASF Ultrafuse', 'Siraya Tech', 'CookieCAD', 'Printed Solid']],
];

export const SPOOL_SIZES = ['250 g', '500 g', '1 kg', '2 kg'];

// maker -> material -> [[colour name, hex], ...]
export const MAKER_COLOURS = {
  SUNLU: {
    PLA: [
      ['Grey', '#75787B'], ['Black', '#000000'], ['Red', '#BC2726'], ['Yellow', '#FFF13F'], ['Green', '#1DAA27'],
      ['Cyan', '#00A3E0'], ['Beige', '#F0E0D6'], ['Ceramic', '#F4F9FF'], ['Bone White', '#EEE7D4'], ['Oak', '#C2B29A'],
      ['Vivid Yellow', '#EAC642'], ['Coffee Brown', '#623412'], ['Magenta', '#C52E79'], ['Roasted Chestnut', '#1D0E07'],
      ['Olive Green', '#5A6D3D'], ['Sunny Orange', '#ED7334'], ['Midnight', '#28334A'], ['Klein Blue', '#1729AB'],
      ['Lavender Purple', '#685BC7'], ['White', '#FFFFFF'],
    ],
  },
};

// "SUNLU matte 8-pack" -> { maker: 'SUNLU', line: 'matte 8-pack' }; an unknown maker -> { maker: '', line: whole text }
export function splitBrand(text) {
  const t = (text || '').trim();
  const all = MAKERS.flatMap((g) => g[1]).sort((a, b) => b.length - a.length);
  const low = t.toLowerCase();
  for (const m of all) {
    const ml = m.toLowerCase();
    if (low === ml || low.startsWith(ml + ' ')) return { maker: m, line: t.slice(m.length).trim() };
  }
  return { maker: '', line: t };
}

export const makerColours = (maker, material) =>
  (MAKER_COLOURS[maker] && MAKER_COLOURS[maker][(material || '').toUpperCase()]) || [];
