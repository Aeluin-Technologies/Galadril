\NeedsTeXFormat{LaTeX2e}
\ProvidesClass{recoursadmin}[2026/12/13 v3.1 Administrative litigation]

\LoadClass[a4paper,fontsize=11pt,DIV=12,BCOR=0mm,parskip=half,
  headings=normal,numbers=noenddot]{scrartcl}
\RequirePackage{iftex}
\ifPDFTeX
  \RequirePackage[T1]{fontenc}
  \RequirePackage[utf8]{inputenc}
\fi
\RequirePackage[french]{babel}
\IfFileExists{fourier.sty}{\RequirePackage{fourier}}{\RequirePackage{mathpazo}}
\ifXeTeX
  \RequirePackage[expansion=false,final]{microtype}
\else
  \RequirePackage[activate={true,nocompatibility},final]{microtype}
\fi
\RequirePackage{csquotes}
\RequirePackage{enumitem}
\RequirePackage{array}
\RequirePackage{amsmath}
\RequirePackage{xcolor}
\RequirePackage{needspace}
\RequirePackage{lastpage}
\RequirePackage{scrlayer-scrpage}
\RequirePackage{etoolbox}
\RequirePackage{xparse}
\RequirePackage[unicode=true,pdfencoding=auto,hidelinks,pdflang={fr-FR}]{hyperref}
\RequirePackage{bookmark}
\RequirePackage{graphicx}

% The offline XeTeX bundle uses T1 Fourier fonts. Map punctuation from
% UTF-8 data to encoded glyphs before reading the injected variables.
\ifXeTeX
  \catcode"00AB=\active \protected\def«{\guillemotleft{}}
  \catcode"00BB=\active \protected\def»{\guillemotright{}}
  \catcode"00BA=\active \protected\defº{\textsuperscript{o}}
  \catcode"00B0=\active \protected\def°{\textsuperscript{o}}
  \catcode"2019=\active \protected\def’{\textquoteright{}}
  \catcode"2018=\active \protected\def‘{\textquoteleft{}}
  \catcode"201C=\active \protected\def“{\textquotedblleft{}}
  \catcode"201D=\active \protected\def”{\textquotedblright{}}
  \catcode"2013=\active \protected\def–{\textendash{}}
  \catcode"2014=\active \protected\def—{\textemdash{}}
  \catcode"2026=\active \protected\def…{\ldots{}}
  \catcode"00A0=\active \protected\def {\nobreakspace{}}
  \catcode"202F=\active \protected\def {\,}
  \catcode"0153=\active \protected\defœ{\oe{}}
  \catcode"0152=\active \protected\defŒ{\OE{}}
  \catcode"20AC=\active \protected\def€{EUR}
\fi

\newcommand{\fontelogo}{\sffamily\bfseries}

\setquotestyle{french}
\definecolor{TitreTexte}{HTML}{20242A}
\definecolor{MetaTexte}{HTML}{626A73}
\definecolor{FondTitre}{HTML}{F5F6F7}
\definecolor{Filet}{HTML}{B9BEC5}
\definecolor{LienJurisprudence}{HTML}{264866}

\setlength{\parindent}{0pt}
\linespread{1.035}\selectfont
\emergencystretch=2.5em
\widowpenalty=10000
\clubpenalty=10000
\displaywidowpenalty=10000
\setkomafont{descriptionlabel}{\normalfont\bfseries}
\setkomafont{disposition}{\normalfont\bfseries\color{TitreTexte}}
\setkomafont{section}{\normalfont\bfseries\large\color{TitreTexte}}
\setkomafont{subsection}{\normalfont\bfseries\normalsize\color{TitreTexte}}
\setkomafont{subsubsection}{\normalfont\bfseries\normalsize\color{TitreTexte}}
\setkomafont{paragraph}{\normalfont\bfseries\normalsize\color{TitreTexte}}

\setcounter{secnumdepth}{4}
\setcounter{tocdepth}{3}
\renewcommand*{\thesection}{\Roman{section}}
\renewcommand*{\thesubsection}{\Alph{subsection}}
\renewcommand*{\thesubsubsection}{\arabic{subsubsection}}
\renewcommand*{\theparagraph}{\alph{paragraph}}
\renewcommand*{\theHsection}{\arabic{section}}
\renewcommand*{\theHsubsection}{\arabic{section}.\arabic{subsection}}
\renewcommand*{\theHsubsubsection}{\arabic{section}.\arabic{subsection}.\arabic{subsubsection}}
\renewcommand*{\theHparagraph}{\arabic{section}.\arabic{subsection}.\arabic{subsubsection}.\arabic{paragraph}}
\renewcommand*{\sectionformat}{\thesection.\enskip}
\renewcommand*{\subsectionformat}{\thesubsection.\enskip}
\renewcommand*{\subsubsectionformat}{\thesubsubsection.\enskip}
\renewcommand*{\paragraphformat}{\theparagraph)\enskip}
\RedeclareSectionCommand[beforeskip=1.45\baselineskip,afterskip=.5\baselineskip]{section}
\RedeclareSectionCommand[beforeskip=.86\baselineskip,afterskip=.20\baselineskip]{subsection}
\RedeclareSectionCommand[beforeskip=.68\baselineskip,afterskip=.15\baselineskip]{subsubsection}
\RedeclareSectionCommand[beforeskip=.52\baselineskip,afterskip=1em]{paragraph}

\makeatletter
\renewcommand*{\sectionlinesformat}[4]{%
  \@hangfrom{\hskip #2#3}{%
    \Ifstr{#1}{section}{\MakeUppercase{#4}}{#4}}%
  \Ifstr{#1}{section}{%
    \par\nobreak\vspace{.29\baselineskip}%
    {\color{Filet}\hrule height .45pt}}{}%
}
\makeatother
\setlist[itemize]{leftmargin=1.55em,itemsep=.28em,topsep=.36em,
  parsep=0pt,partopsep=0pt,label=\textendash}
\setlist[enumerate]{itemsep=.34em,topsep=.38em,parsep=0pt,partopsep=0pt}

\makeatletter
\newcommand{\ra@nom}{}
\newcommand{\ra@civilite}{}
\newcommand{\ra@adresse}{}
\newcommand{\ra@email}{}
\newcommand{\ra@qualite}{}
\newcommand{\ra@defendeur}{}
\newcommand{\ra@definitiondefendeur}{}
\newcommand{\ra@siege}{}
\newcommand{\ra@representation}{}
\newcommand{\ra@juridiction}{}
\newcommand{\ra@juridictioncourte}{}
\newcommand{\ra@adressegreffe}{}
\newcommand{\ra@ville}{}
\newcommand{\ra@date}{\today}
\newcommand{\ra@numero}{}
\newcommand{\ra@mode}{fond}
\newcommand{\ra@nature}{requete}
\newcommand{\ra@typememoire}{complementaire}
\newcommand{\ra@nummemoire}{}
\newcommand{\ra@soustitre}{}
\newcommand{\ra@titrelibre}{}
\newcommand{\ra@objet}{}
\newcommand{\ra@recipient}{}
\newcommand{\ra@qualifentete}{}

\newcommand{\ra@logo}{}
\newcommand{\ra@textelogo}{}
\newcommand{\ra@direction}{}
\newcommand{\ra@suivipar}{}

\newcommand{\DefinirEnteteInstitutionnel}[4]{%
  \gdef\ra@logo{#1}%
  \gdef\ra@textelogo{#2}%
  \gdef\ra@direction{#3}%
  \gdef\ra@suivipar{#4}%
}

\newcommand{\DefinirRequerant}[5]{%
  \gdef\ra@nom{#1}\gdef\ra@civilite{#2}\gdef\ra@adresse{#3}%
  \gdef\ra@email{#4}\gdef\ra@qualite{#5}}
\newcommand{\DefinirDefendeur}[4]{%
  \gdef\ra@defendeur{#1}\gdef\ra@definitiondefendeur{#2}%
  \gdef\ra@siege{#3}\gdef\ra@representation{#4}}
\newcommand{\DefinirJuridiction}[3]{%
  \gdef\ra@juridiction{#1}\gdef\ra@juridictioncourte{#2}%
  \gdef\ra@adressegreffe{#3}}

% The same catalogue drives validation, headings and PDF titles.
\newcommand{\ra@regime}[4]{%
  \csdef{ra@regime@#1}{#2}%
  \csdef{ra@requete@#1}{#3}%
  \csdef{ra@article@#1}{#4}}
\ra@regime{fond}{Recours au fond}{Requête introductive d'instance}{}
\ra@regime{rep}{Recours pour excès de pouvoir}{Requête introductive d'instance}{}
\ra@regime{plein-contentieux}{Plein contentieux}{Requête de plein contentieux}{}
\ra@regime{appel}{Appel}{Requête d'appel}{}
\ra@regime{cassation}{Cassation}{Pourvoi en cassation}{}
\ra@regime{autre}{}{Requête}{}
\ra@regime{suspension}{Référé-suspension}{Requête en référé-suspension}{L.~521-1}
\ra@regime{liberte}{Référé-liberté}{Requête en référé-liberté}{L.~521-2}
\ra@regime{conservatoire}{Référé conservatoire (mesures utiles)}{Requête en référé conservatoire}{L.~521-3}
\ra@regime{mesures-utiles}{Référé mesures utiles}{Requête en référé mesures utiles}{L.~521-3}
\ra@regime{modification}{Modification de mesures}{Requête en modification de mesures}{L.~521-4}
\csdef{ra@memoire@replique}{Mémoire en réplique}
\csdef{ra@memoire@defense}{Mémoire en défense}
\csdef{ra@memoire@duplique}{Mémoire en duplique}
\csdef{ra@memoire@complementaire}{Mémoire complémentaire}
\csdef{ra@memoire@observations}{Mémoire en observations}
\csdef{ra@memoire@recapitulatif}{Mémoire récapitulatif}
\csdef{ra@acte@requete}{\csuse{ra@requete@\ra@mode}}
\csdef{ra@acte@memoire}{\csuse{ra@memoire@\ra@typememoire}}
\csdef{ra@acte@note}{Note}
\csdef{ra@acte@note-delibere}{Note en délibéré}
\csdef{ra@acte@bordereau}{Bordereau des pièces}
\csdef{ra@acte@courrier}{Correspondance contentieuse}

\ExplSyntaxOn
\cs_new_protected:Npn \ra@check #1#2
  {\regex_match:nnF {#1}{#2}
    {\ClassError{recoursadmin}{Invalid~identifier}{Check~the~reference~format.}}}
\cs_new_protected:Npn \ra@key #1
  {\ra@check{\A[A-Za-z0-9][A-Za-z0-9_.:\-]{0,95}\Z}{#1}}
\cs_new_protected:Npn \ra@required #1
  {\tl_if_blank:nT {#1}{\ClassError{recoursadmin}{Missing~value}{Supply~a~nonblank~value.}}}
\cs_new_protected:Npn \ra@numeric #1
  {\ra@check{\A[1-9][0-9]{0,3}\Z}{#1}}
\ExplSyntaxOff
\newcommand{\ra@choice}[2]{%
  \ra@key{#2}%
  \ifcsdef{ra@#1@#2}{}{\ClassError{recoursadmin}{Unknown #1}{Check the document settings.}}}
\newcommand{\DeclarerDossier}[3]{%
  \ra@key{#1}\ra@choice{regime}{#3}%
  \ifcsdef{ra@mode@#1}{\ClassError{recoursadmin}{Duplicate dossier}{Use another key.}}{}%
  \csgdef{ra@num@#1}{#2}\csgdef{ra@mode@#1}{#3}}
\newcommand{\ChoisirDossier}[1]{%
  \ra@choice{mode}{#1}%
  \csletcs{ra@numero}{ra@num@#1}\csletcs{ra@mode}{ra@mode@#1}}
\newcommand{\NatureActe}[1]{\ra@choice{acte}{#1}\gdef\ra@nature{#1}}
\newcommand{\ModeRefere}[1]{%
  \ra@choice{regime}{#1}%
  \ifcsempty{ra@article@#1}{\ClassError{recoursadmin}{Expected a refere}{Select a summary proceeding.}}{}%
  \gdef\ra@mode{#1}}
\newcommand{\ModeFond}{\gdef\ra@mode{fond}}
\newcommand{\ModeREP}{\gdef\ra@mode{rep}}
\newcommand{\ModePleinContentieux}{\gdef\ra@mode{plein-contentieux}}
\newcommand{\ModeAutre}{\gdef\ra@mode{autre}}
\newcommand{\TypeMemoire}[1]{\ra@choice{memoire}{#1}\gdef\ra@typememoire{#1}}
\newcommand{\NumeroMemoire}[1]{\ra@numeric{#1}\gdef\ra@nummemoire{#1}}
\newcommand{\SousTitreDocument}[1]{\gdef\ra@soustitre{#1}}
\newcommand{\TitreDocumentLibre}[1]{\gdef\ra@titrelibre{#1}}
\newcommand{\ObjetActe}[1]{\gdef\ra@objet{#1}}
\newcommand{\DateDepot}[1]{\gdef\ra@date{#1}}
\newcommand{\VilleSignature}[1]{\gdef\ra@ville{#1}}
\newcommand{\DestinataireCourrier}[1]{\gdef\ra@recipient{#1}}
\newcommand{\QualificationEntete}[1]{\gdef\ra@qualifentete{#1}}

\newcommand{\Requerant}{\ra@nom}
\newcommand{\Defendeur}{\ra@defendeur}
\newcommand{\NumeroDossier}{\ra@numero}
\newcommand{\Juridiction}{\ra@juridiction}
\newcommand{\DateDocument}{\ra@date}
\newcommand{\NumeroDossierAffiche}{%
  \ifdefstring{\ra@mode}{autre}{}{%
    \ifdefempty{\ra@numero}{instance non encore enregistrée}{\no~\ra@numero}%
  }%
}

\newcommand{\ra@nomregime}{\csuse{ra@regime@\ra@mode}}
\newcommand{\ra@fondement}{%
  \ra@nomregime
  \ifcsempty{ra@article@\ra@mode}{}{ -- article \csuse{ra@article@\ra@mode} du code de justice administrative}}
\newcommand{\ra@titrebas}{%
  \csuse{ra@acte@\ra@nature}%
  \ifdefstring{\ra@nature}{memoire}{\ifdefempty{\ra@nummemoire}{}{~\no~\ra@nummemoire}}{}}
\newcommand{\ra@titre}{%
  \ifdefempty{\ra@titrelibre}{\MakeUppercase{\csuse{ra@acte@\ra@nature}}%
    \ifdefstring{\ra@nature}{memoire}{\ifdefempty{\ra@nummemoire}{}{~\No~\ra@nummemoire}}{}}{\MakeUppercase{\ra@titrelibre}}}
\newcommand{\ra@piedauto}{%
  \parbox[t]{.83\textwidth}{\raggedright\ra@titrebas
    \ifdefempty{\ra@juridictioncourte}{}{ -- \ra@juridictioncourte}%
    \ifdefempty{\ra@numero}{}{\space\no~\ra@numero}}}
\newcommand{\ra@decision}{}
\newcommand{\ra@position}{}
\newcommand{\ra@signataire}{}
\newcommand{\ra@pour}{}
\newcommand{\ra@contre}{}
\newcommand{\DecisionAttaquee}[1]{\ra@required{#1}\gdef\ra@decision{#1}}
\newcommand{\Signataire}[1]{\ra@required{#1}\gdef\ra@signataire{#1}}
\ExplSyntaxOn
\NewDocumentCommand{\PositionAuteur}{m}
  {\ra@check{\A(requerant|defendeur)\Z}{#1}\gdef\ra@position{#1}}
\NewDocumentCommand{\AjouterParties}{mm}
  {
    \ra@check{\A(pour|contre)\Z}{#1}\ra@required{#2}
    \csgappto{ra@#1}{#2\par}
  }
\NewDocumentCommand{\AjouterPartie}{mmmmm}
  {
    \ra@check{\A(pour|contre)\Z}{#1}\ra@required{#2}\ra@required{#3}
    \csgappto{ra@#1}{\ra@partie{#2}{#3}{#4}{#5}}
  }
\ExplSyntaxOff
\newcommand{\ra@partie}[4]{%
  \textbf{#1}\ifstrequal{#2}{partie défenderesse}{}{, #2}\ifblank{#3}{}{, #3}\ifblank{#4}{}{, #4}.\par}
\newcommand{\ra@demandeur}{%
  \ifdefempty{\ra@nom}{}{%
    \textbf{\ifdefempty{\ra@civilite}{}{\ra@civilite{} }\ra@nom}%
    \ifdefempty{\ra@qualite}{}{, \ra@qualite}%
    \ifdefstring{\ra@nature}{requete}{%
      \ifdefempty{\ra@adresse}{}{, \ra@adresse}%
      \ifdefempty{\ra@email}{}{, courriel : \ra@email}}{}.\par}}
\newcommand{\ra@adversaire}{%
  \ifdefempty{\ra@defendeur}{}{%
    \textbf{\ra@defendeur}%
    \ifdefempty{\ra@definitiondefendeur}{}{%
      \ifdefstring{\ra@definitiondefendeur}{partie défenderesse}{}{, \ra@definitiondefendeur}}%
    \ifdefstring{\ra@nature}{requete}{\ifdefempty{\ra@siege}{}{, \ra@siege}}{}%
    \ifdefempty{\ra@representation}{}{, \ra@representation}.\par}}
\AtBeginDocument{%
  \ifdefempty{\ra@position}{%
    \def\ra@position{requerant}%
    \ifdefstring{\ra@nature}{memoire}{%
      \ifdefstring{\ra@typememoire}{defense}{\def\ra@position{defendeur}}{}%
      \ifdefstring{\ra@typememoire}{duplique}{\def\ra@position{defendeur}}{}}{}}{}%
  \ifdefempty{\ra@signataire}{%
    \ifdefstring{\ra@position}{defendeur}{\let\ra@signataire\ra@defendeur}{\let\ra@signataire\ra@nom}}{}%
  \ifdefstring{\ra@mode}{autre}{\csdef{ra@acte@courrier}{Correspondance}}{}%
  % Only public catalogue values enter metadata. Never expand vault fields here.
  \hypersetup{pdftitle={\csname ra@acte@\ra@nature\endcsname},
    pdfauthor={},pdfsubject={\csname ra@regime@\ra@mode\endcsname}}%
  \ifoot*{\ra@piedauto}%
}
\makeatother

\clearpairofpagestyles
\KOMAoptions{footsepline=.25pt}
\setkomafont{pageheadfoot}{\normalfont\footnotesize\color{MetaTexte}}
\setkomafont{pagefoot}{\normalfont\footnotesize\color{MetaTexte}}
\setkomafont{footsepline}{\color{Filet}}
% One physical page count for the filing and its detached inventory.
\ofoot*{\pagemark/\pageref*{LastPage}}
\pagestyle{scrheadings}

\makeatletter
\newcommand{\ra@cartouchetitre}{%
 \begin{center}%
 \begingroup\setlength{\fboxsep}{8pt}%
 \fcolorbox{Filet}{FondTitre}{\parbox{.84\textwidth}{%
   \centering\color{TitreTexte}%
   {\bfseries\large \ra@titre\par}%
   \ifdefempty{\ra@soustitre}{}{%
     \vspace{.25em}{\bfseries\normalsize\ra@soustitre\par}}%
 }}%
 \endgroup\end{center}}

\newcommand{\ra@rubrique}[1]{%
  \par\needspace{3\baselineskip}\addvspace{.45em}%
  \noindent{\bfseries\color{TitreTexte}#1~:}\nobreak\enspace\ignorespaces}
\newcommand{\ra@pourcontre}{%
  \ra@rubrique{POUR}%
  \ifdefstring{\ra@position}{defendeur}{\ra@adversaire}{\ra@demandeur}\ra@pour
  \ra@rubrique{CONTRE}%
  \ifdefstring{\ra@position}{defendeur}{\ra@demandeur}{\ra@adversaire}\ra@contre}
\newcommand{\ra@catdossier}{%
  \ifcsempty{ra@article@\ra@mode}{%
    \ifboolexpr{test {\ifdefstring{\ra@mode}{fond}} or
               test {\ifdefstring{\ra@mode}{rep}} or
               test {\ifdefstring{\ra@mode}{plein-contentieux}}}%
      {Fond}{\ra@nomregime}}{Référé}}
\newcommand{\ra@ligneinstance}{%
  \ifdefempty{\ra@numero}{%
    \ifdefempty{\ra@qualifentete}{\ra@fondement}{\ra@qualifentete}%
  }{%
    Dossier \no~\ra@numero
    \ifdefstring{\ra@mode}{autre}{}{~(\ra@catdossier)}%
    \ifdefempty{\ra@qualifentete}{%
      \ifcsempty{ra@article@\ra@mode}{}{%
        \par Article \csuse{ra@article@\ra@mode} du code de justice administrative}%
    }{\par\ra@qualifentete}%
  }}
\newcommand{\EnteteContentieux}{%
  \begin{center}
    {\large\bfseries\color{TitreTexte}\MakeUppercase{\ra@juridiction}\par}
    {\small\color{MetaTexte}\ra@ligneinstance\par}
  \end{center}%
  \ifdefstring{\ra@nature}{bordereau}{%
    \ifdefempty{\ra@soustitre}{}{\begin{center}\small\ra@soustitre\end{center}}}{\ra@cartouchetitre}%
  \ra@pourcontre
  % Legacy sources may identify the decision without supplying a subject.
  \ifdefempty{\ra@objet}
    {\ifdefempty{\ra@decision}{}{\ra@rubrique{OBJET}\ra@decision\par}}
    {\ra@rubrique{OBJET}\ra@objet\par}%
  \vspace{.35em}}

\newcommand{\ra@afficherenteteinst}{%
  \begin{minipage}[t]{.58\textwidth}
    \raggedright
    \ifdefempty{\ra@logo}{}{%
      \raisebox{-.35\height}{\includegraphics[height=3cm]{\ra@logo}}\enskip
    }%
    \ifdefempty{\ra@textelogo}{}{%
      \begin{minipage}[c]{.65\textwidth}
        {\fontelogo\large\color{TitreTexte}\ra@textelogo}%
      \end{minipage}%
    }%
    \par\smallskip%
    \ifdefempty{\ra@direction}{}{%
      {\bfseries\color{TitreTexte}\ra@direction}\par\vspace{.6em}%
    }%
    {\bfseries Dossier suivi par :} \\
    \ifdefempty{\ra@suivipar}{\ra@signataire\ifdefempty{\ra@email}{}{\\ \ra@email}}{\ra@suivipar}%
  \end{minipage}%
}

\newcommand{\EnteteCourrier}{%
 {\small\color{MetaTexte}%
   \ifdefempty{\ra@logo}{%
     \ifdefempty{\ra@textelogo}{%
       \textbf{\color{TitreTexte}\ra@signataire}%
       \ifdefempty{\ra@adresse}{}{\\[-.05em]\ra@adresse}%
       \ifdefempty{\ra@email}{}{\\[-.05em]\ra@email}\par
     }{%
       \ra@afficherenteteinst
     }%
   }{%
     \ra@afficherenteteinst
   }%
 }%
 \vspace{.78cm}%
 \begin{flushright}\begin{minipage}{.49\textwidth}\raggedright
   \ifdefempty{\ra@recipient}{\ra@adressegreffe}{\ra@recipient}%
 \end{minipage}\end{flushright}
 \vspace{.20cm}\hfill \ifdefempty{\ra@ville}{}{\ra@ville, }le \ra@date\par
 \vspace{.66cm}\ra@cartouchetitre\vspace{.34cm}%
 \ifdefstring{\ra@mode}{autre}{}{%
   \textbf{\ifdefstring{\ra@mode}{fond}{Recours en annulation}{\ra@nomregime} \NumeroDossierAffiche}%
     {} -- \ra@nom{} c/ \ra@defendeur\par
 }%
 \ifdefempty{\ra@objet}{}{\textbf{Objet :} \ra@objet\par}%
 \vspace{.75em}}

\newcommand{\EnteteDocument}{%
 \ifdefstring{\ra@nature}{courrier}{\EnteteCourrier}{\EnteteContentieux}}

\newcommand{\SalutationCourrier}[1][Madame, Monsieur,]{#1\par\medskip}
\newcommand{\FormuleCourrier}[1][Je vous prie d'agréer, Madame, Monsieur, l'expression de ma considération respectueuse.]{%
 \par\Needspace{10\baselineskip}\medskip #1\par\SignatureCourrier}
\makeatother

\newcommand{\TitrePartie}[1]{\needspace{5\baselineskip}\section{#1}}
\newcommand{\SousTitre}[1]{\needspace{3\baselineskip}\subsection{#1}}
\newcommand{\SousSousTitre}[1]{\needspace{3\baselineskip}\subsubsection{#1}}

\newcounter{paragraphecontentieux}
\newif\ifParagraphesNumerotes
\ParagraphesNumerotesfalse
\newcommand{\NumeroterParagraphes}{\ParagraphesNumerotestrue}
\newcommand{\NePasNumeroterParagraphes}{\ParagraphesNumerotesfalse}
\newcommand{\ParagrapheNumerote}{%
  \par\addvspace{.12\baselineskip}%
  \ifParagraphesNumerotes
    \refstepcounter{paragraphecontentieux}%
    \noindent\textbf{\arabic{paragraphecontentieux}.}\enspace
  \else\noindent\fi}
\newcommand{\ReinitialiserParagraphes}{\setcounter{paragraphecontentieux}{0}}

\newif\ifRecoursCitationAttribution
\RenewDocumentEnvironment{quote}{o +b}{%
  \par\addvspace{.65\baselineskip}%
  \begin{addmargin}[1.15em]{1.15em}%
  \noindent\begingroup\small\itshape\color{TitreTexte}%
  \enquote{#2}\par\endgroup
  \IfNoValueF{#1}{%
    \par\smallskip\noindent\hfill
    \begin{minipage}{.94\linewidth}\raggedleft\footnotesize\normalfont
      \color{MetaTexte}\RecoursCitationAttributiontrue#1\end{minipage}\par}%
  \end{addmargin}%
  \par\addvspace{.38\baselineskip}%
}{}
\NewDocumentEnvironment{citationjuridique}{o +b}{%
  \IfNoValueTF{#1}{\begin{quote}#2\end{quote}}%
    {\begin{quote}[{#1}]#2\end{quote}}%
}{}
\newcommand{\SousPoint}[1]{\needspace{3\baselineskip}\paragraph{#1}}
\newcommand{\Renvoi}[1]{\hyperref[#1]{\ref*{#1}, p.~\pageref*{#1}}}
\newcommand{\ParCesMotifs}{%
 \par\ifGaladrilSignatureFields\Needspace{14\baselineskip}\else\Needspace{10\baselineskip}\fi\phantomsection\addcontentsline{toc}{section}{Par ces motifs}%
 \par\addvspace{.9em}\begin{center}
 {\large\bfseries\color{TitreTexte}\MakeUppercase{Par ces motifs :}}
 \end{center}\vspace{-.15em}{\color{Filet}\hrule height .55pt}
 \vspace{.55em}}
\makeatletter
% Opt-in widgets preserve ordinary exports and avoid an unavailable eforms bundle.
\newif\ifGaladrilSignatureFields
\newcommand{\GaladrilEnableSignatureFields}{%
  \ifXeTeX
    \ifGaladrilSignatureFields\else
      \GaladrilSignatureFieldstrue
      \AddToHook{shipout/firstpage}{%
        \special{pdf:obj @galadrilsigfields []}%
        \special{pdf:put @catalog << /AcroForm << /Fields @galadrilsigfields /SigFlags 3 >> >>}}%
    \fi
  \else
    \ClassError{recoursadmin}{Signature fields require XeTeX}{Compile with Tectonic.}%
  \fi}
\@onlypreamble\GaladrilEnableSignatureFields
\ExplSyntaxOn
\prop_new:N \g_ra_signature_slots_prop
\NewDocumentCommand{\GaladrilSignatureSlot}{mmm}
 {
  \ifGaladrilSignatureFields
    \regex_match:nnTF {\A[a-z][a-z0-9\-]{0,55}\Z} {#1}
      {
        \prop_if_in:NnTF \g_ra_signature_slots_prop {#1}
          {\ClassError{recoursadmin}{Duplicate~signature~field}{Use~unique~names.}}
          {
            \prop_gput:Nnn \g_ra_signature_slots_prop {#1} {}
            \leavevmode\hbox_to_wd:nn {#2}
              {
                \vrule width 0pt height #3 depth 0pt
                \special{pdf:ann~@galadrilsig#1~width~\dim_eval:n{#2}~
                  height~\dim_eval:n{#3}~depth~0pt~
                  <</Subtype~/Widget~/FT~/Sig~/T~(galadril:#1)~/F~4~/P~@thispage>>}
                \special{pdf:put~@galadrilsigfields~@galadrilsig#1}
                \hfil
              }
          }
      }
      {\ClassError{recoursadmin}{Invalid~signature~field~name}{Use~lowercase~ASCII,~digits~and~hyphens.}}
  \fi
 }
\ExplSyntaxOff
% Keep the closing lines and the taller widget on the same page.
\newlength{\ra@signatureheight}
\setlength{\ra@signatureheight}{64bp}
\newcommand{\SignatureRequerant}{\ra@signature{claimant}{\ra@nom}}
\newcommand{\SignatureActe}{%
  \ifdefstring{\ra@position}{defendeur}{\ra@signature{respondent}{\ra@signataire}}{\ra@signature{claimant}{\ra@signataire}}}
\newcommand{\ra@signature}[2]{%
 \par\ifGaladrilSignatureFields\needspace{\dimexpr\ra@signatureheight+5\baselineskip\relax}\fi
 \addvspace{1.45em}\ifdefempty{\ra@ville}{Le}{Fait à \ra@ville{} le} \ra@date.\par
 \ifGaladrilSignatureFields\else\vspace{1.4cm}\fi\hfill\begin{minipage}{.42\textwidth}
 \centering
 \ifGaladrilSignatureFields\GaladrilSignatureSlot{#1}{136bp}{\ra@signatureheight}\par\fi
 #2\end{minipage}\par}
\newcommand{\SignatureCourrier}{%
 \par\addvspace{1.30em}\hfill
 \begin{minipage}{.42\textwidth}\centering
 \ifGaladrilSignatureFields\GaladrilSignatureSlot{sender}{136bp}{\ra@signatureheight}\par\fi
 \ra@signataire\end{minipage}\par}
\makeatother
\makeatletter
\newcommand{\TitreBordereau}[1]{%
 % A standalone inventory already carries its own court and parties heading.
 \ifdefstring{\ra@nature}{bordereau}{}{\clearpage}%
 \phantomsection\label{ra-inventory-start}%
 \addcontentsline{toc}{section}{#1}%
 \begin{center}{\large\bfseries\color{TitreTexte}\MakeUppercase{#1}}\end{center}
 \vspace{-.15em}{\color{Filet}\hrule height .55pt}\vspace{.65em}}

\ExplSyntaxOn
\seq_new:N \g_ra_pieces_seq
\prop_new:N \g_ra_pieces_prop
\int_new:N \g_ra_piece_compteur_int
\bool_new:N \g_ra_inventory_bool
\cs_new_protected:Npn \ra_declarer_piece:nn #1#2
 {
  \ra@numeric{#1}\ra@required{#2}
  \bool_if:NT \g_ra_inventory_bool
    {\ClassError{recoursadmin}{Inventory~already~printed}{Declare~all~exhibits~before~printing.}}
  \seq_if_empty:NF \g_ra_pieces_seq
    {
      \int_compare:nNnF {#1} = {\g_ra_piece_compteur_int+1}
        {\ClassError{recoursadmin}{Nonconsecutive~exhibit}{Check~order,~duplicates~and~gaps.}}
    }
  \prop_gput:Nnn \g_ra_pieces_prop {#1} {#2}
  \seq_gput_right:Nn \g_ra_pieces_seq {#1}
  \int_gset:Nn \g_ra_piece_compteur_int {#1}
 }
\NewDocumentCommand{\DeclarerPiece}{mm}{\ra_declarer_piece:nn {#1}{#2}}
\NewDocumentCommand{\AjouterPiece}{m}
 {\exp_args:Nx \ra_declarer_piece:nn {\int_eval:n{\g_ra_piece_compteur_int+1}} {#1}}
\NewExpandableDocumentCommand{\DernierePiece}{}{\int_use:N \g_ra_piece_compteur_int}
\cs_new_protected:Npn \ra_piece_lien:nn #1#2
 {
  \prop_if_in:NnF \g_ra_pieces_prop {#1}
    {\ClassError{recoursadmin}{Unknown~exhibit}{Declare~the~exhibit~first.}}
  \cs_if_exist:cTF {r@ra-piece-#1}
    {\hyperref[ra-piece-#1]{#2}}
    {#2}
 }
\cs_new_protected:Npn \ra_piece_ref:n #1
 {\ra_piece_lien:nn {#1}{pièce~\no~#1}}
\NewDocumentCommand{\RefPiece}{m}{\exp_args:Nx \ra_piece_ref:n {#1}}
\cs_new_protected:Npn \ra_citation_piece:nn #1#2
 {
  \ra_piece_lien:nn {#1}{Pièce~\no~#1}~:~
  \prop_item:Nn \g_ra_pieces_prop {#1}
  \IfNoValueF{#2}{~(#2)}
 }
\cs_new_protected:Npn \ra_citation_piece_display:nn #1#2
 {
  \ifRecoursCitationAttribution
    \ra_citation_piece:nn {#1}{#2}
  \else
    \par\nobreak\addvspace{.38\baselineskip}\nobreak
    \begingroup\interlinepenalty=10000
      \raggedleft\footnotesize\itshape\color{MetaTexte}
      \ra_citation_piece:nn {#1}{#2}\par
    \endgroup
    \addvspace{.34\baselineskip}
  \fi
 }
\NewDocumentCommand{\CitationPiece}{o m}{\exp_args:Nx \ra_citation_piece_display:nn {#2}{#1}}
\NewCommandCopy{\CitePiece}{\CitationPiece}
\NewCommandCopy{\pieceint}{\CitationPiece}

% The compiler escapes all text. Only the class can select commands.
\seq_new:N \l_ra_rows_seq
\cs_new_protected:Npn \ra_load_piece:w #1.#2\q_stop
 {\DeclarerPiece{#1}{#2}}
\NewDocumentCommand{\ChargerPiecesGOL}{+m}
 {
  \seq_set_split:Nnn \l_ra_rows_seq {\par} {#1}
  \seq_map_inline:Nn \l_ra_rows_seq
   {
    \tl_if_blank:nF {##1}
     {
      \regex_match:nnTF {\A[1-9][0-9]{0,3}\.} {##1}
       {\ra_load_piece:w ##1\q_stop}
       {\ClassError{recoursadmin}{Invalid~inventory~row}{Check~the~GOL~projection.}}
     }
   }
 }
\cs_new_protected:Npn \ra_load_fact:w #1|#2\q_stop
 {\needspace{5\baselineskip}#2\par\int_compare:nNnT {#1}>{0}{\CitePiece{#1}}}
\NewDocumentCommand{\ChronologieGOL}{+m}
 {
  \seq_set_split:Nnn \l_ra_rows_seq {\par} {#1}
  \seq_map_inline:Nn \l_ra_rows_seq
   {
    \regex_match:nnTF {\A[0-9]{1,4}\|} {##1}
     {\ra_load_fact:w ##1\q_stop}
     {\ClassError{recoursadmin}{Invalid~timeline~row}{Check~the~GOL~projection.}}
   }
 }
\cs_new_protected:Npn \ra_load_ground:w [moyen]#1\q_stop
 {\ra@required{#1}\SousSousTitre{#1}}
\NewDocumentCommand{\DiscussionGOL}{+m}
 {
  \seq_set_split:Nnn \l_ra_rows_seq {\par} {#1}
  \seq_map_inline:Nn \l_ra_rows_seq
   {
    \str_case:nnF {##1}
     {
      {[recevabilite]}{\SousTitre{Sur~la~recevabilité~de~la~requête}}
      {[externe]}{\SousTitre{Sur~la~légalité~externe~de~la~décision~attaquée}}
      {[interne]}{\SousTitre{Sur~la~légalité~interne~de~la~décision~attaquée}}
      {[accessoires]}{\SousTitre{Sur~les~conclusions~accessoires}}
     }
     {
      \regex_match:nnTF {\A\[moyen\]} {##1}
       {\ra_load_ground:w ##1\q_stop}
       {##1\par}
     }
   }
 }

\tl_new:N \l_ra_court_tl
\NewDocumentCommand{\ConclusionsGOL}{+m}
 {
  \tl_set_eq:NN \l_ra_court_tl \ra@juridiction
  \regex_replace_once:nnN {\A[Tt]ribunal\b} {tribunal} \l_ra_court_tl
  \regex_replace_once:nnN {\A[Cc]our\b} {cour} \l_ra_court_tl
  Il~est~demandé~
  \exp_args:NnV \regex_match:nnTF {\Acour\b} \l_ra_court_tl {à~la~}{au~}
  \tl_use:N \l_ra_court_tl~:\par\nobreak
  \seq_set_split:Nnn \l_ra_rows_seq {\par} {#1}
  \begin{itemize}[leftmargin=2.4em,labelsep=.55em,itemsep=.48em]
   \seq_map_indexed_inline:Nn \l_ra_rows_seq
    {
     \ra@required{##2}
     \item[##1\textsuperscript{o})] {##2}
    }
  \end{itemize}
 }

\NewDocumentCommand{\BordereauPieces}{}
 {
  \bool_if:NT \g_ra_inventory_bool
    {\ClassError{recoursadmin}{Duplicate~inventory}{Print~the~inventory~only~once.}}
  \bool_gset_true:N \g_ra_inventory_bool
  \TitreBordereau{Bordereau~des~pièces}
  \seq_if_empty:NTF \g_ra_pieces_seq
   {Aucune~pièce~déclarée~dans~cette~écriture.}
   {
    \begin{description}[
      font=\bfseries,
      style=multiline,
      align=left,
      leftmargin=2.45cm,
      labelwidth=2.20cm,
      labelsep=.25cm,
      topsep=.20em,
      itemsep=.90em,
      parsep=0pt,
      partopsep=0pt]
      \seq_map_inline:Nn \g_ra_pieces_seq
       {\item[{\makebox[2.20cm][r]{Pièce~\no~##1~:}}]\phantomsection\label{ra-piece-##1}\prop_item:Nn \g_ra_pieces_prop {##1}}
    \end{description}
   }
 }

% Citations remain explicit. Catalogue identifiers build canonical links only.
\prop_new:N \g_ra_normes_prop
\NewDocumentCommand{\DeclarerNorme}{mmm O{}}
 {
  \ra@key{#1}\ra@required{#2}\ra@required{#3}
  \prop_if_in:NnT \g_ra_normes_prop {#1}
    {\ClassError{recoursadmin}{Duplicate~norm}{Use~a~unique~key.}}
  \tl_if_empty:nTF {#4}
    {\prop_gput:Nnn \g_ra_normes_prop {#1}{article~#2~du~#3}}
    {
      \ra@check{\A LEGIARTI[0-9]{12}\Z}{#4}
      \prop_gput:Nnn \g_ra_normes_prop {#1}
        {{\color{LienJurisprudence}\exp_args:Nx \href{https\c_colon_str //www.legifrance.gouv.fr/codes/article_lc/#4}{article~#2}}~du~#3}
    }
 }
\NewDocumentCommand{\Norme}{m}
 {
   \prop_if_in:NnTF \g_ra_normes_prop {#1}
     {\prop_item:Nn \g_ra_normes_prop {#1}}
     {\ClassError{recoursadmin}{Unknown~norm}{Declare~the~norm~first.}}
 }

\prop_new:N \g_ra_arrets_prop
\bool_new:N \g_ra_arrets_liens_bool
\bool_gset_true:N \g_ra_arrets_liens_bool
\NewDocumentCommand{\DesactiverLiensJurisprudence}{}{\bool_gset_false:N \g_ra_arrets_liens_bool}
\NewDocumentCommand{\ActiverLiensJurisprudence}{}{\bool_gset_true:N \g_ra_arrets_liens_bool}
\tl_new:N \l_ra_arret_titre_tl
\tl_new:N \l_ra_arret_ecli_tl
\tl_new:N \l_ra_arret_url_tl
\tl_new:N \l_ra_arret_id_tl
\tl_new:N \l_ra_arret_fonds_tl
\tl_new:N \l_ra_arret_destination_tl
\keys_define:nn {ra/arret}
 {
   titre .tl_set:N = \l_ra_arret_titre_tl,
   ecli .tl_set:N = \l_ra_arret_ecli_tl,
   url .tl_set:N = \l_ra_arret_url_tl,
   legifrance .tl_set:N = \l_ra_arret_id_tl,
   fonds .choice:,
   fonds / ceta .code:n = {\tl_set:Nn \l_ra_arret_fonds_tl {ceta}},
   fonds / juri .code:n = {\tl_set:Nn \l_ra_arret_fonds_tl {juri}},
 }
\cs_new_protected:Npn \ra_arret_enregistrer:nnnnn #1#2#3#4#5
 {
  \prop_if_in:NnTF \g_ra_arrets_prop {#1/juridiction}
   {\ClassError{recoursadmin}{Arret~`#1'~deja~declare}{Chaque~cle~doit~etre~unique.}}
   {
    \tl_clear:N \l_ra_arret_titre_tl
    \tl_clear:N \l_ra_arret_ecli_tl
    \tl_clear:N \l_ra_arret_url_tl
    \tl_clear:N \l_ra_arret_id_tl
    \tl_set:Nn \l_ra_arret_fonds_tl {ceta}
    \ra@key{#1}\ra@required{#2}\ra@required{#3}\ra@required{#4}
    \keys_set:nn {ra/arret} {#5}
    \tl_if_empty:NF \l_ra_arret_ecli_tl
      {\exp_args:NnV \ra@check {\A ECLI:[A-Z]{2}:[A-Z0-9.]+:[0-9]{4}:[A-Z0-9.]{1,25}\Z} \l_ra_arret_ecli_tl}
    \tl_if_empty:NF \l_ra_arret_url_tl
      {
        \exp_args:NnV \ra@check {\A https://[A-Za-z0-9.\-]+/[A-Za-z0-9./_:\-?=&]+\Z} \l_ra_arret_url_tl
        \tl_if_empty:NF \l_ra_arret_id_tl
          {\ClassError{recoursadmin}{Ambiguous~link}{Choose~url~or~legifrance.}}
      }
    \tl_if_empty:NF \l_ra_arret_id_tl
      {
        \str_if_eq:VnTF \l_ra_arret_fonds_tl {ceta}
          {\exp_args:NnV \ra@check {\A CETATEXT[0-9]{12}\Z} \l_ra_arret_id_tl}
          {\exp_args:NnV \ra@check {\A JURITEXT[0-9]{12}\Z} \l_ra_arret_id_tl}
      }
    \prop_gput:Nnn \g_ra_arrets_prop {#1/juridiction} {#2}
    \prop_gput:Nnn \g_ra_arrets_prop {#1/date} {#3}
    \prop_gput:Nnn \g_ra_arrets_prop {#1/numero} {#4}
    \prop_gput:NnV \g_ra_arrets_prop {#1/titre} \l_ra_arret_titre_tl
    \prop_gput:NnV \g_ra_arrets_prop {#1/ecli} \l_ra_arret_ecli_tl
    \tl_if_empty:NTF \l_ra_arret_url_tl
     {
       \tl_if_empty:NF \l_ra_arret_id_tl
        {
          \tl_set:Nx \l_ra_arret_url_tl
            {https\char_generate:nn {58}{12}//www.legifrance.gouv.fr/\l_ra_arret_fonds_tl/id/\l_ra_arret_id_tl}
        }
     }{}
    \prop_gput:NnV \g_ra_arrets_prop {#1/url} \l_ra_arret_url_tl
   }
 }
\NewDocumentCommand{\DeclarerArret}{mmmm O{}}
 {\ra_arret_enregistrer:nnnnn {#1}{#2}{#3}{#4}{#5}}
\cs_new:Npn \ra_arret_valeur:nn #1#2
 {\prop_item:Nn \g_ra_arrets_prop {#1/#2}}
\cs_new_protected:Npn \ra_arret_reference:nn #1#2
 {
  \ra_arret_valeur:nn {#1}{juridiction},~
  \ra_arret_valeur:nn {#1}{date},~
  \prop_get:NnN \g_ra_arrets_prop {#1/titre} \l_ra_arret_titre_tl
  \tl_if_empty:NF \l_ra_arret_titre_tl
    {\emph{\tl_use:N \l_ra_arret_titre_tl},~}
  \no~\ra_arret_lien:nnn {#1}{\ra_arret_valeur:nn {#1}{numero}}{#2}
 }
\cs_new_protected:Npn \ra_arret_lien:nnn #1#2#3
 {
  \tl_set:Nx \l_ra_arret_destination_tl {\ra_arret_valeur:nn {#1}{url}}
  \bool_if:nTF {#3 && \g_ra_arrets_liens_bool}
   {
    \tl_if_empty:NTF \l_ra_arret_destination_tl
     {#2}
     {{\color{LienJurisprudence}%
        \exp_args:NV \href \l_ra_arret_destination_tl {#2}}}
   }
   {#2}
 }
\cs_new_protected:Npn \ra_arret_afficher:nnnn #1#2#3#4
 {
  \prop_if_in:NnTF \g_ra_arrets_prop {#1/juridiction}
   {
    \str_if_eq:nnT {#4}{parenthese} {\textup{(}}
    \ra_arret_reference:nn {#1}{#3}
    \tl_if_blank:nF {#2} {,~#2}
    \str_if_eq:nnT {#4}{parenthese} {\textup{)}}
   }
   {\ClassError{recoursadmin}{Arret~`#1'~non~declare}{Ajouter~sa~reference~dans~jurisprudence.tex.}}
 }
\NewDocumentCommand{\Arret}{s O{} m}
 {\IfBooleanTF{#1}{\ra_arret_afficher:nnnn {#3}{#2}{\c_false_bool}{hors}}{\ra_arret_afficher:nnnn {#3}{#2}{\c_true_bool}{hors}}}
\NewDocumentCommand{\ArretParenthese}{s O{} m}
 {\IfBooleanTF{#1}{\ra_arret_afficher:nnnn {#3}{#2}{\c_false_bool}{parenthese}}{\ra_arret_afficher:nnnn {#3}{#2}{\c_true_bool}{parenthese}}}
\NewDocumentCommand{\FicheArret}{m}
 {\ra_arret_afficher:nnnn {#1}{}{\c_true_bool}{hors}%
  \prop_get:NnNT \g_ra_arrets_prop {#1/ecli} \l_ra_arret_ecli_tl
    {\tl_if_empty:NF \l_ra_arret_ecli_tl
       {\space (ECLI :~\tl_use:N \l_ra_arret_ecli_tl)}}}
\ExplSyntaxOff
\makeatother
\endinput
