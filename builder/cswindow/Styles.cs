// The window's own look for WPF's standard controls, so nothing looks like a plain Windows control on the glass: dropdowns as pills with a
// rounded list, thin rounded scrollbars, sliders with the ring's colours, and tooltips of glass. Applied to the whole app, again at every
// switch between light and dark.
using System.Windows;
using System.Windows.Markup;

namespace BuilderWindow
{
    public static class Styles
    {
        static string Hex(string key) { var c = Pal.C(key); return string.Format("#{0:X2}{1:X2}{2:X2}{3:X2}", c.A, c.R, c.G, c.B); }

        public static void Apply()
        {
            var menu = Pal.Dark ? "#FF1B242D" : "#FFFFFFFF";
            var thumb = Pal.Dark ? "#55FFFFFF" : "#4417212B";
            var thumbHover = Pal.Dark ? "#88FFFFFF" : "#7717212B";
            var xaml = @"
<ResourceDictionary xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation' xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml'>
  <LinearGradientBrush x:Key='ring' StartPoint='0,0.5' EndPoint='1,0.5'><GradientStop Color='{ring1}' Offset='0'/><GradientStop Color='{ring2}' Offset='1'/></LinearGradientBrush>

  <Style TargetType='ComboBox'>
    <Setter Property='Foreground' Value='{text}'/>
    <Setter Property='FontSize' Value='13'/>
    <Setter Property='FontWeight' Value='SemiBold'/>
    <Setter Property='MaxDropDownHeight' Value='320'/>
    <Setter Property='ScrollViewer.CanContentScroll' Value='False'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ComboBox'>
          <Grid>
            <ToggleButton Focusable='False' ClickMode='Press' Cursor='Hand'
                          IsChecked='{Binding IsDropDownOpen, Mode=TwoWay, RelativeSource={RelativeSource TemplatedParent}}'>
              <ToggleButton.Template>
                <ControlTemplate TargetType='ToggleButton'>
                  <Border x:Name='bd' CornerRadius='17' Background='{glass}' BorderBrush='{glassLine}' BorderThickness='1.5'>
                    <Path HorizontalAlignment='Right' VerticalAlignment='Center' Margin='0,2,14,0' Data='M0,0 L4.5,4.5 L9,0'
                          Stroke='{muted}' StrokeThickness='1.8' StrokeStartLineCap='Round' StrokeEndLineCap='Round'/>
                  </Border>
                  <ControlTemplate.Triggers>
                    <Trigger Property='IsMouseOver' Value='True'><Setter TargetName='bd' Property='Background' Value='{glassStrong}'/></Trigger>
                    <Trigger Property='IsChecked' Value='True'><Setter TargetName='bd' Property='BorderBrush' Value='{StaticResource ring}'/><Setter TargetName='bd' Property='BorderThickness' Value='2.5'/></Trigger>
                  </ControlTemplate.Triggers>
                </ControlTemplate>
              </ToggleButton.Template>
            </ToggleButton>
            <ContentPresenter IsHitTestVisible='False' Margin='14,0,34,0' VerticalAlignment='Center'
                              Content='{TemplateBinding SelectionBoxItem}' ContentTemplate='{TemplateBinding SelectionBoxItemTemplate}'/>
            <Popup x:Name='PART_Popup' IsOpen='{TemplateBinding IsDropDownOpen}' Placement='Bottom' AllowsTransparency='True' Focusable='False' PopupAnimation='Fade'>
              <Border Margin='6,4,6,12' MinWidth='{Binding ActualWidth, RelativeSource={RelativeSource TemplatedParent}}'
                      MaxHeight='{TemplateBinding MaxDropDownHeight}' CornerRadius='14' Background='{menu}' BorderBrush='{line}' BorderThickness='1' Padding='5'>
                <Border.Effect><DropShadowEffect BlurRadius='16' ShadowDepth='4' Direction='270' Opacity='0.28'/></Border.Effect>
                <ScrollViewer VerticalScrollBarVisibility='Auto'><ItemsPresenter KeyboardNavigation.DirectionalNavigation='Contained'/></ScrollViewer>
              </Border>
            </Popup>
          </Grid>
          <ControlTemplate.Triggers>
            <Trigger Property='IsEnabled' Value='False'><Setter Property='Opacity' Value='0.45'/></Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <Style TargetType='ComboBoxItem'>
    <Setter Property='Foreground' Value='{text}'/>
    <Setter Property='FontWeight' Value='Normal'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ComboBoxItem'>
          <Border x:Name='bd' CornerRadius='9' Padding='12,7,12,7' Background='Transparent'>
            <ContentPresenter/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property='IsSelected' Value='True'><Setter Property='Foreground' Value='{accentText}'/><Setter Property='FontWeight' Value='Bold'/></Trigger>
            <Trigger Property='IsHighlighted' Value='True'><Setter TargetName='bd' Property='Background' Value='{navActive}'/></Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <ControlTemplate x:Key='thumb' TargetType='Thumb'>
    <Border x:Name='t' CornerRadius='6' Background='{thumb}' Margin='1'/>
    <ControlTemplate.Triggers>
      <Trigger Property='IsMouseOver' Value='True'><Setter TargetName='t' Property='Background' Value='{thumbHover}'/></Trigger>
      <Trigger Property='IsDragging' Value='True'><Setter TargetName='t' Property='Background' Value='{StaticResource ring}'/></Trigger>
    </ControlTemplate.Triggers>
  </ControlTemplate>
  <Style x:Key='page' TargetType='RepeatButton'>
    <Setter Property='Focusable' Value='False'/>
    <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='RepeatButton'><Border Background='Transparent'/></ControlTemplate></Setter.Value></Setter>
  </Style>
  <Style TargetType='ScrollBar'>
    <Setter Property='Width' Value='14'/>
    <Setter Property='MinWidth' Value='14'/>
    <Setter Property='Margin' Value='0,4,3,4'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ScrollBar'>
          <Track x:Name='PART_Track' IsDirectionReversed='True'>
            <Track.DecreaseRepeatButton><RepeatButton Style='{StaticResource page}' Command='ScrollBar.PageUpCommand'/></Track.DecreaseRepeatButton>
            <Track.IncreaseRepeatButton><RepeatButton Style='{StaticResource page}' Command='ScrollBar.PageDownCommand'/></Track.IncreaseRepeatButton>
            <Track.Thumb><Thumb Template='{StaticResource thumb}' MinHeight='36'/></Track.Thumb>
          </Track>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
    <Style.Triggers>
      <Trigger Property='Orientation' Value='Horizontal'>
        <Setter Property='Width' Value='Auto'/>
        <Setter Property='MinWidth' Value='0'/>
        <Setter Property='Height' Value='10'/>
        <Setter Property='MinHeight' Value='10'/>
        <Setter Property='Margin' Value='4,0,4,3'/>
        <Setter Property='Template'>
          <Setter.Value>
            <ControlTemplate TargetType='ScrollBar'>
              <Track x:Name='PART_Track'>
                <Track.DecreaseRepeatButton><RepeatButton Style='{StaticResource page}' Command='ScrollBar.PageLeftCommand'/></Track.DecreaseRepeatButton>
                <Track.IncreaseRepeatButton><RepeatButton Style='{StaticResource page}' Command='ScrollBar.PageRightCommand'/></Track.IncreaseRepeatButton>
                <Track.Thumb><Thumb Template='{StaticResource thumb}' MinWidth='36'/></Track.Thumb>
              </Track>
            </ControlTemplate>
          </Setter.Value>
        </Setter>
      </Trigger>
    </Style.Triggers>
  </Style>
  <Style TargetType='ScrollViewer'>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ScrollViewer'>
          <Grid>
            <Grid.ColumnDefinitions><ColumnDefinition/><ColumnDefinition Width='Auto'/></Grid.ColumnDefinitions>
            <Grid.RowDefinitions><RowDefinition/><RowDefinition Height='Auto'/></Grid.RowDefinitions>
            <ScrollContentPresenter x:Name='PART_ScrollContentPresenter' CanContentScroll='{TemplateBinding CanContentScroll}' Margin='{TemplateBinding Padding}'/>
            <ScrollBar x:Name='PART_VerticalScrollBar' Grid.Column='1' Value='{TemplateBinding VerticalOffset}' Maximum='{TemplateBinding ScrollableHeight}'
                       ViewportSize='{TemplateBinding ViewportHeight}' Visibility='{TemplateBinding ComputedVerticalScrollBarVisibility}'/>
            <ScrollBar x:Name='PART_HorizontalScrollBar' Grid.Row='1' Orientation='Horizontal' Value='{TemplateBinding HorizontalOffset}' Maximum='{TemplateBinding ScrollableWidth}'
                       ViewportSize='{TemplateBinding ViewportWidth}' Visibility='{TemplateBinding ComputedHorizontalScrollBarVisibility}'/>
          </Grid>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <Style TargetType='Slider'>
    <Setter Property='Height' Value='26'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='Slider'>
          <Track x:Name='PART_Track'>
            <Track.DecreaseRepeatButton>
              <RepeatButton Command='Slider.DecreaseLarge' Focusable='False'>
                <RepeatButton.Template><ControlTemplate TargetType='RepeatButton'><Border Height='8' CornerRadius='4,0,0,4' Background='{StaticResource ring}'/></ControlTemplate></RepeatButton.Template>
              </RepeatButton>
            </Track.DecreaseRepeatButton>
            <Track.IncreaseRepeatButton>
              <RepeatButton Command='Slider.IncreaseLarge' Focusable='False'>
                <RepeatButton.Template><ControlTemplate TargetType='RepeatButton'><Border Height='8' CornerRadius='0,4,4,0' Background='{track}'/></ControlTemplate></RepeatButton.Template>
              </RepeatButton>
            </Track.IncreaseRepeatButton>
            <Track.Thumb>
              <Thumb>
                <Thumb.Template>
                  <ControlTemplate TargetType='Thumb'>
                    <Ellipse Width='22' Height='22' Fill='White' Stroke='{glassLine}' StrokeThickness='1'>
                      <Ellipse.Effect><DropShadowEffect BlurRadius='6' ShadowDepth='1' Direction='270' Opacity='0.3'/></Ellipse.Effect>
                    </Ellipse>
                  </ControlTemplate>
                </Thumb.Template>
              </Thumb>
            </Track.Thumb>
          </Track>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <Style TargetType='ToolTip'>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ToolTip'>
          <Border CornerRadius='12' Background='{menu}' BorderBrush='{line}' BorderThickness='1' Padding='10,6,10,6' Margin='4' MaxWidth='360'>
            <Border.Effect><DropShadowEffect BlurRadius='10' ShadowDepth='2' Direction='270' Opacity='0.25'/></Border.Effect>
            <ContentPresenter TextElement.Foreground='{text}' TextElement.FontSize='13'>
              <ContentPresenter.Resources><Style TargetType='TextBlock'><Setter Property='TextWrapping' Value='Wrap'/></Style></ContentPresenter.Resources>
            </ContentPresenter>
          </Border>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>
</ResourceDictionary>";
            foreach (var key in new[] { "ring1", "ring2", "text", "muted", "glass", "glassStrong", "glassLine", "line", "accentText", "navActive", "track" })
                xaml = xaml.Replace("{" + key + "}", Hex(key));
            xaml = xaml.Replace("{menu}", menu).Replace("{thumbHover}", thumbHover).Replace("{thumb}", thumb);
            var styles = (ResourceDictionary)XamlReader.Parse(xaml);
            var app = Application.Current.Resources;
            app.MergedDictionaries.Clear();
            app.MergedDictionaries.Add(styles);
        }
    }
}
